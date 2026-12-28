/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Minimal VTK-free native OpenCASCADE C ABI for Angelo's Parametric B-Rep CAD kernel
 * (`cad_occt_backend.py`). Replaces 382 MiB of monolithic OCP + vtkmodules wheels with a
 * ~36 MiB self-contained OCCT closure that loads in ~15 ms.
 */

#include <BRepBndLib.hxx>
#include <BRepBuilderAPI_Transform.hxx>
#include <BRepFilletAPI_MakeChamfer.hxx>
#include <BRepFilletAPI_MakeFillet.hxx>
#include <BRepMesh_IncrementalMesh.hxx>
#include <BRepOffsetAPI_MakeThickSolid.hxx>
#include <BRepPrimAPI_MakeBox.hxx>
#include <BRepPrimAPI_MakeCylinder.hxx>
#include <BRep_Tool.hxx>
#include <BRepAlgoAPI_Common.hxx>
#include <BRepAlgoAPI_Cut.hxx>
#include <BRepAlgoAPI_Fuse.hxx>
#include <Bnd_Box.hxx>
#include <IGESControl_Reader.hxx>
#include <IGESControl_Writer.hxx>
#include <Poly_Triangulation.hxx>
#include <STEPControl_Reader.hxx>
#include <STEPControl_Writer.hxx>
#include <Standard_Failure.hxx>
#include <Standard_Version.hxx>
#include <TopAbs_Orientation.hxx>
#include <TopAbs_ShapeEnum.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TopTools_ListOfShape.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Edge.hxx>
#include <TopoDS_Face.hxx>
#include <TopoDS_Shape.hxx>
#include <gp_Ax2.hxx>
#include <gp_Dir.hxx>
#include <gp_Pnt.hxx>
#include <gp_Trsf.hxx>
#include <gp_Vec.hxx>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

#if defined(_WIN32) || defined(__CYGWIN__)
#  define ANGELO_OCCT_API extern "C" __declspec(dllexport)
#else
#  define ANGELO_OCCT_API extern "C" __attribute__((visibility("default")))
#endif

namespace {

void write_err(char *buf, int len, const char *msg)
{
  if (buf == nullptr || len <= 0) {
    return;
  }
  std::snprintf(buf, static_cast<size_t>(len), "%s", msg ? msg : "OpenCASCADE error");
}

void *wrap_shape(const TopoDS_Shape &shape, const char *label, char *err, int err_len)
{
  if (shape.IsNull()) {
    char msg[160];
    std::snprintf(msg, sizeof(msg), "OpenCASCADE %s produced a null shape", label);
    write_err(err, err_len, msg);
    return nullptr;
  }
  return new TopoDS_Shape(shape);
}

struct CellKey {
  int64_t x, y, z;
  bool operator==(const CellKey &o) const
  {
    return x == o.x && y == o.y && z == o.z;
  }
};

struct CellKeyHash {
  size_t operator()(const CellKey &k) const noexcept
  {
    uint64_t h = static_cast<uint64_t>(k.x) * 73856093ULL;
    h ^= static_cast<uint64_t>(k.y) * 19349663ULL;
    h ^= static_cast<uint64_t>(k.z) * 83492791ULL;
    return static_cast<size_t>(h);
  }
};

struct FlatCellGrid {
  struct Slot {
    CellKey key;
    int head = -1;
  };

  std::vector<Slot> table;
  std::vector<int> next_idx;
  size_t mask = 0;
  size_t used = 0;

  explicit FlatCellGrid(size_t expected_verts)
  {
    size_t cap = 256;
    const size_t target = std::max<size_t>(256, expected_verts * 2);
    while (cap < target) {
      cap <<= 1;
    }
    table.resize(cap);
    mask = cap - 1;
    next_idx.reserve(expected_verts);
  }

  static size_t hash_key(const CellKey &k) noexcept
  {
    return CellKeyHash{}(k);
  }

  void rehash()
  {
    const size_t new_cap = table.size() * 2;
    const size_t new_mask = new_cap - 1;
    std::vector<Slot> next_table(new_cap);
    for (const Slot &s : table) {
      if (s.head == -1) {
        continue;
      }
      size_t pos = hash_key(s.key) & new_mask;
      while (next_table[pos].head != -1) {
        pos = (pos + 1) & new_mask;
      }
      next_table[pos] = s;
    }
    table.swap(next_table);
    mask = new_mask;
  }

  int find_head(const CellKey &k) const noexcept
  {
    size_t pos = hash_key(k) & mask;
    while (true) {
      const Slot &s = table[pos];
      if (s.head == -1) {
        return -1;
      }
      if (s.key == k) {
        return s.head;
      }
      pos = (pos + 1) & mask;
    }
  }

  void insert(const CellKey &k, int vert_idx)
  {
    if (vert_idx < 0) {
      return;
    }
    if ((used + 1) * 2 >= table.size()) {
      rehash();
    }
    if (size_t(vert_idx) >= next_idx.size()) {
      next_idx.resize(size_t(vert_idx) + 1, -1);
    }
    size_t pos = hash_key(k) & mask;
    while (true) {
      Slot &s = table[pos];
      if (s.head == -1) {
        s.key = k;
        s.head = vert_idx;
        next_idx[size_t(vert_idx)] = -1;
        used++;
        return;
      }
      if (s.key == k) {
        next_idx[size_t(vert_idx)] = s.head;
        s.head = vert_idx;
        return;
      }
      pos = (pos + 1) & mask;
    }
  }
};

}  // namespace

ANGELO_OCCT_API const char *angelo_occt_version(void)
{
  return OCC_VERSION_COMPLETE;
}

ANGELO_OCCT_API void angelo_occt_shape_free(void *handle)
{
  delete static_cast<TopoDS_Shape *>(handle);
}

ANGELO_OCCT_API void *angelo_occt_make_box(
    double ox, double oy, double oz, double sx, double sy, double sz, char *err, int err_len)
{
  try {
    BRepPrimAPI_MakeBox mk(gp_Pnt(ox - 0.5 * sx, oy - 0.5 * sy, oz), sx, sy, sz);
    mk.Build();
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE BOX failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "BOX", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE BOX threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_make_cylinder(
    double ox, double oy, double oz, double radius, double height, char *err, int err_len)
{
  try {
    gp_Ax2 ax(gp_Pnt(ox, oy, oz), gp_Dir(0.0, 0.0, 1.0));
    BRepPrimAPI_MakeCylinder mk(ax, radius, height);
    mk.Build();
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE CYLINDER failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "CYLINDER", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE CYLINDER threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_make_ring_band(
    double inner_radius, double thickness, double width, char *err, int err_len)
{
  try {
    BRepPrimAPI_MakeCylinder mk_outer(inner_radius + thickness, width);
    mk_outer.Build();
    BRepPrimAPI_MakeCylinder mk_inner(inner_radius, width + 0.002);
    mk_inner.Build();
    if (!mk_outer.IsDone() || !mk_inner.IsDone()) {
      write_err(err, err_len, "OpenCASCADE RING cylinder failed");
      return nullptr;
    }
    gp_Trsf tr;
    tr.SetTranslation(gp_Vec(0.0, 0.0, -0.001));
    BRepBuilderAPI_Transform xform(mk_inner.Shape(), tr, Standard_True);
    xform.Build();
    if (!xform.IsDone()) {
      write_err(err, err_len, "OpenCASCADE RING transform failed");
      return nullptr;
    }
    BRepAlgoAPI_Cut cut(mk_outer.Shape(), xform.Shape());
    cut.SetRunParallel(Standard_True);
    cut.SetUseOBB(Standard_True);
    cut.Build();
    if (!cut.IsDone()) {
      write_err(err, err_len, "OpenCASCADE RING cut failed");
      return nullptr;
    }
    return wrap_shape(cut.Shape(), "RING_CUT", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE RING threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_boolean(
    void *a_handle, void *b_handle, int op, char *err, int err_len)
{
  if (!a_handle || !b_handle) {
    write_err(err, err_len, "OpenCASCADE BOOLEAN received null shape");
    return nullptr;
  }
  const TopoDS_Shape &a = *static_cast<TopoDS_Shape *>(a_handle);
  const TopoDS_Shape &b = *static_cast<TopoDS_Shape *>(b_handle);
  try {
    if (op == 0) {
      BRepAlgoAPI_Fuse mk(a, b);
      mk.SetRunParallel(Standard_True);
      mk.SetUseOBB(Standard_True);
      mk.Build();
      if (!mk.IsDone()) {
        write_err(err, err_len, "OpenCASCADE FUSE failed");
        return nullptr;
      }
      return wrap_shape(mk.Shape(), "FUSE", err, err_len);
    }
    if (op == 1) {
      BRepAlgoAPI_Cut mk(a, b);
      mk.SetRunParallel(Standard_True);
      mk.SetUseOBB(Standard_True);
      mk.Build();
      if (!mk.IsDone()) {
        write_err(err, err_len, "OpenCASCADE CUT failed");
        return nullptr;
      }
      return wrap_shape(mk.Shape(), "CUT", err, err_len);
    }
    BRepAlgoAPI_Common mk(a, b);
    mk.SetRunParallel(Standard_True);
    mk.SetUseOBB(Standard_True);
    mk.Build();
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE COMMON failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "COMMON", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE BOOLEAN threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_fillet_all(
    void *shape_handle, double radius, char *err, int err_len)
{
  if (!shape_handle) {
    write_err(err, err_len, "OpenCASCADE FILLET received null shape");
    return nullptr;
  }
  const TopoDS_Shape &shape = *static_cast<TopoDS_Shape *>(shape_handle);
  try {
    BRepFilletAPI_MakeFillet mk(shape);
    for (TopExp_Explorer exp(shape, TopAbs_EDGE); exp.More(); exp.Next()) {
      mk.Add(radius, TopoDS::Edge(exp.Current()));
    }
    mk.Build();
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE FILLET failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "FILLET", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE FILLET threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_chamfer_all(
    void *shape_handle, double dist, char *err, int err_len)
{
  if (!shape_handle) {
    write_err(err, err_len, "OpenCASCADE CHAMFER received null shape");
    return nullptr;
  }
  const TopoDS_Shape &shape = *static_cast<TopoDS_Shape *>(shape_handle);
  try {
    BRepFilletAPI_MakeChamfer mk(shape);
    for (TopExp_Explorer exp(shape, TopAbs_EDGE); exp.More(); exp.Next()) {
      mk.Add(dist, TopoDS::Edge(exp.Current()));
    }
    mk.Build();
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE CHAMFER failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "CHAMFER", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE CHAMFER threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_shell(
    void *shape_handle, double thickness, int open_top, char *err, int err_len)
{
  if (!shape_handle) {
    write_err(err, err_len, "OpenCASCADE SHELL received null shape");
    return nullptr;
  }
  const TopoDS_Shape &shape = *static_cast<TopoDS_Shape *>(shape_handle);
  try {
    TopTools_ListOfShape faces_rm;
    if (open_top) {
      TopoDS_Face top_face;
      bool found_top = false;
      double max_z = -1e18;
      for (TopExp_Explorer exp(shape, TopAbs_FACE); exp.More(); exp.Next()) {
        TopoDS_Face f = TopoDS::Face(exp.Current());
        Bnd_Box bb;
        BRepBndLib::Add(f, bb);
        if (!bb.IsVoid()) {
          const double cz = 0.5 * (bb.CornerMin().Z() + bb.CornerMax().Z());
          if (!found_top || cz > max_z) {
            max_z = cz;
            top_face = f;
            found_top = true;
          }
        }
      }
      if (found_top) {
        faces_rm.Append(top_face);
      }
    }
    BRepOffsetAPI_MakeThickSolid mk;
    mk.MakeThickSolidByJoin(shape, faces_rm, -thickness, 1e-4);
    if (!mk.IsDone()) {
      write_err(err, err_len, "OpenCASCADE SHELL failed");
      return nullptr;
    }
    return wrap_shape(mk.Shape(), "SHELL", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE SHELL threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API int angelo_occt_tessellate(void *shape_handle,
                                           double chord_tol,
                                           double **out_verts,
                                           int *out_num_verts,
                                           int **out_faces,
                                           int *out_num_faces,
                                           char *err,
                                           int err_len)
{
  if (!shape_handle || !out_verts || !out_num_verts || !out_faces || !out_num_faces) {
    write_err(err, err_len, "OpenCASCADE TESSELLATE invalid arguments");
    return 0;
  }
  *out_verts = nullptr;
  *out_num_verts = 0;
  *out_faces = nullptr;
  *out_num_faces = 0;

  const TopoDS_Shape &shape = *static_cast<TopoDS_Shape *>(shape_handle);
  try {
    const double lin_defl = std::max(1e-5, chord_tol * 0.001);
    BRepMesh_IncrementalMesh mesher(shape, lin_defl, Standard_False, 0.35, Standard_True);
    (void)mesher;

    size_t est_nodes = 0;
    size_t est_tris = 0;
    for (TopExp_Explorer exp(shape, TopAbs_FACE); exp.More(); exp.Next()) {
      TopLoc_Location loc;
      Handle(Poly_Triangulation) tri = BRep_Tool::Triangulation(TopoDS::Face(exp.Current()), loc);
      if (!tri.IsNull()) {
        est_nodes += static_cast<size_t>(tri->NbNodes());
        est_tris += static_cast<size_t>(tri->NbTriangles());
      }
    }

    std::vector<double> verts;
    std::vector<int> faces;
    verts.reserve(std::max<size_t>(est_nodes, 256) * 3);
    faces.reserve(std::max<size_t>(est_tris, 512) * 3);

    constexpr double weld_tol = 1e-5;
    constexpr double inv_tol = 1.0 / weld_tol;
    constexpr double weld_tol_sq = weld_tol * weld_tol;
    FlatCellGrid grid(std::max<size_t>(est_nodes, 256));

    auto weld_vertex = [&](double x, double y, double z) -> int {
      const int64_t gx = static_cast<int64_t>(std::floor(x * inv_tol));
      const int64_t gy = static_cast<int64_t>(std::floor(y * inv_tol));
      const int64_t gz = static_cast<int64_t>(std::floor(z * inv_tol));
      for (int dx = -1; dx <= 1; dx++) {
        for (int dy = -1; dy <= 1; dy++) {
          for (int dz = -1; dz <= 1; dz++) {
            for (int idx = grid.find_head(CellKey{gx + dx, gy + dy, gz + dz}); idx != -1;
                 idx = grid.next_idx[idx])
            {
              const double vx = verts[idx * 3 + 0];
              const double vy = verts[idx * 3 + 1];
              const double vz = verts[idx * 3 + 2];
              const double ddx = x - vx;
              const double ddy = y - vy;
              const double ddz = z - vz;
              if (ddx * ddx + ddy * ddy + ddz * ddz <= weld_tol_sq) {
                return idx;
              }
            }
          }
        }
      }
      const int idx = static_cast<int>(verts.size() / 3);
      verts.push_back(x);
      verts.push_back(y);
      verts.push_back(z);
      grid.insert(CellKey{gx, gy, gz}, idx);
      return idx;
    };

    for (TopExp_Explorer exp(shape, TopAbs_FACE); exp.More(); exp.Next()) {
      const TopoDS_Face face = TopoDS::Face(exp.Current());
      TopLoc_Location loc;
      Handle(Poly_Triangulation) tri = BRep_Tool::Triangulation(face, loc);
      if (tri.IsNull()) {
        continue;
      }
      const bool is_id = loc.IsIdentity();
      gp_Trsf trsf;
      if (!is_id) {
        trsf = loc.Transformation();
      }
      const int nb_nodes = tri->NbNodes();
      std::vector<int> local_map(static_cast<size_t>(nb_nodes) + 1, 0);
      for (int i = 1; i <= nb_nodes; i++) {
        gp_Pnt pt = tri->Node(i);
        if (!is_id) {
          pt.Transform(trsf);
        }
        local_map[i] = weld_vertex(pt.X(), pt.Y(), pt.Z());
      }
      const bool rev = (face.Orientation() == TopAbs_REVERSED);
      const int nb_tris = tri->NbTriangles();
      for (int i = 1; i <= nb_tris; i++) {
        int i1 = 0, i2 = 0, i3 = 0;
        tri->Triangle(i).Get(i1, i2, i3);
        const int a = local_map[i1];
        const int b = local_map[i2];
        const int c = local_map[i3];
        if (a != b && b != c && c != a) {
          faces.push_back(a);
          faces.push_back(rev ? c : b);
          faces.push_back(rev ? b : c);
        }
      }
    }

    const int n_verts = static_cast<int>(verts.size() / 3);
    const int n_faces = static_cast<int>(faces.size() / 3);
    if (n_verts > 0) {
      *out_verts = static_cast<double *>(std::malloc(verts.size() * sizeof(double)));
      if (!*out_verts) {
        write_err(err, err_len, "Out of memory allocating tessellated vertices");
        return 0;
      }
      std::memcpy(*out_verts, verts.data(), verts.size() * sizeof(double));
    }
    if (n_faces > 0) {
      *out_faces = static_cast<int *>(std::malloc(faces.size() * sizeof(int)));
      if (!*out_faces) {
        std::free(*out_verts);
        *out_verts = nullptr;
        write_err(err, err_len, "Out of memory allocating tessellated faces");
        return 0;
      }
      std::memcpy(*out_faces, faces.data(), faces.size() * sizeof(int));
    }
    *out_num_verts = n_verts;
    *out_num_faces = n_faces;
    return 1;
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return 0;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE TESSELLATE threw an exception");
    return 0;
  }
}

ANGELO_OCCT_API void angelo_occt_free_mesh(double *verts, int *faces)
{
  std::free(verts);
  std::free(faces);
}

ANGELO_OCCT_API void *angelo_occt_read_step(const char *filepath, char *err, int err_len)
{
  if (!filepath || !*filepath) {
    write_err(err, err_len, "Empty STEP filepath");
    return nullptr;
  }
  try {
    STEPControl_Reader reader;
    if (reader.ReadFile(filepath) != IFSelect_RetDone) {
      write_err(err, err_len, "Failed to read STEP file");
      return nullptr;
    }
    reader.TransferRoots();
    return wrap_shape(reader.OneShape(), "STEP_READ", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE STEP read threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API void *angelo_occt_read_iges(const char *filepath, char *err, int err_len)
{
  if (!filepath || !*filepath) {
    write_err(err, err_len, "Empty IGES filepath");
    return nullptr;
  }
  try {
    IGESControl_Reader reader;
    if (reader.ReadFile(filepath) != IFSelect_RetDone) {
      write_err(err, err_len, "Failed to read IGES file");
      return nullptr;
    }
    reader.TransferRoots();
    return wrap_shape(reader.OneShape(), "IGES_READ", err, err_len);
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return nullptr;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE IGES read threw an exception");
    return nullptr;
  }
}

ANGELO_OCCT_API int angelo_occt_write_step(
    void *shape_handle, const char *filepath, char *err, int err_len)
{
  if (!shape_handle || !filepath || !*filepath) {
    write_err(err, err_len, "Invalid STEP write arguments");
    return 0;
  }
  try {
    STEPControl_Writer writer;
    writer.Transfer(*static_cast<TopoDS_Shape *>(shape_handle), STEPControl_AsIs);
    if (writer.Write(filepath) != IFSelect_RetDone) {
      write_err(err, err_len, "Failed to write STEP file");
      return 0;
    }
    return 1;
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return 0;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE STEP write threw an exception");
    return 0;
  }
}

ANGELO_OCCT_API int angelo_occt_write_iges(
    void *shape_handle, const char *filepath, char *err, int err_len)
{
  if (!shape_handle || !filepath || !*filepath) {
    write_err(err, err_len, "Invalid IGES write arguments");
    return 0;
  }
  try {
    IGESControl_Writer writer;
    writer.AddShape(*static_cast<TopoDS_Shape *>(shape_handle));
    if (!writer.Write(filepath)) {
      write_err(err, err_len, "Failed to write IGES file");
      return 0;
    }
    return 1;
  }
  catch (const Standard_Failure &e) {
    write_err(err, err_len, e.GetMessageString());
    return 0;
  }
  catch (...) {
    write_err(err, err_len, "OpenCASCADE IGES write threw an exception");
    return 0;
  }
}
