/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>

#include "BLI_path_utils.hh"
#include "BLI_string_ref.hh"

#include "BLT_translation.hh"

#include "RNA_define.hh"
#include "RNA_enum_types.hh"

#include "rna_internal.hh"

#include "IMB_colormanagement.hh"

namespace blender {

static const EnumPropertyItem rna_enum_ocio_config_source_items[] = {
    {int(ColorManagedConfigSource::EnvBlenderOCIO),
     "BLENDER_OCIO",
     0,
     "BLENDER_OCIO environment variable",
     "The BLENDER_OCIO environment variable"},
    {int(ColorManagedConfigSource::EnvOCIO),
     "OCIO",
     0,
     "OCIO environment variable",
     "The OCIO environment variable"},
    {int(ColorManagedConfigSource::Project),
     "PROJECT",
     0,
     "Project",
     "The active project's OpenColorIO configuration setting"},
    {int(ColorManagedConfigSource::Blender),
     "BLENDER",
     0,
     "Blender",
     "The OpenColorIO configuration bundled with Angelo"},
    {int(ColorManagedConfigSource::Fallback),
     "FALLBACK",
     0,
     "Fallback",
     "The built-in fallback configuration, if loading other configurations failed"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blender

#ifdef RNA_RUNTIME

#  include "DNA_windowmanager_types.h"

#  include "BKE_blender_project.hh"
#  include "BKE_global.hh"
#  include "BKE_lib_id.hh"
#  include "BKE_main.hh"
#  include "BKE_mesh.hh"

namespace blender {

/* all the list begin functions are added manually here, Main is not in SDNA */

static bool rna_Main_use_autopack_get(PointerRNA * /*ptr*/)
{
  if (G.fileflags & G_FILE_AUTOPACK) {
    return 1;
  }

  return 0;
}

static void rna_Main_use_autopack_set(PointerRNA * /*ptr*/, bool value)
{
  if (value) {
    G.fileflags |= G_FILE_AUTOPACK;
  }
  else {
    G.fileflags &= ~G_FILE_AUTOPACK;
  }
}

static bool rna_Main_is_saved_get(PointerRNA *ptr)
{
  const Main *bmain = static_cast<Main *>(ptr->data);
  return (bmain->filepath[0] != '\0');
}

static bool rna_Main_is_dirty_get(PointerRNA *ptr)
{
  /* XXX, not totally nice to do it this way, should store in main ? */
  Main *bmain = static_cast<Main *>(ptr->data);
  wmWindowManager *wm;
  if ((wm = bmain->wm.first())) {
    return !wm->file_saved;
  }

  return true;
}

static void rna_Main_filepath_get(PointerRNA *ptr, char *value)
{
  Main *bmain = static_cast<Main *>(ptr->data);
  strcpy(value, bmain->filepath);
}

static int rna_Main_filepath_length(PointerRNA *ptr)
{
  Main *bmain = static_cast<Main *>(ptr->data);
  return strlen(bmain->filepath);
}

#  if 0
static void rna_Main_filepath_set(PointerRNA *ptr, const char *value)
{
  Main *bmain = (Main *)ptr->data;
  STRNCPY(bmain->filepath, value);
}
#  endif

static PointerRNA rna_Main_colorspace_get(PointerRNA *ptr)
{
  Main *bmain = static_cast<Main *>(ptr->data);
  return PointerRNA(nullptr, RNA_BlendFileColorspace, &bmain->colorspace);
}

static void rna_MainColorspace_ocio_config_path_get(PointerRNA * /*ptr*/, char *value)
{
  strcpy(value, IMB_colormanagement_config_path_get().c_str());
}

static int rna_MainColorspace_ocio_config_path_length(PointerRNA * /*ptr*/)
{
  return IMB_colormanagement_config_path_get().size();
}

static int rna_MainColorspace_ocio_config_source_get(PointerRNA * /*ptr*/)
{
  return int(IMB_colormanagement_config_source_get());
}

static int rna_MainColorspace_working_space_get(PointerRNA *ptr)
{
  MainColorspace *colorspace = ptr->data_as<MainColorspace>();
  return IMB_colormanagement_working_space_get_named_index(colorspace->scene_linear_name);
}

static const EnumPropertyItem *rna_MainColorspace_working_space_itemf(bContext * /*C*/,
                                                                      PointerRNA * /*ptr*/,
                                                                      PropertyRNA * /*prop*/,
                                                                      bool *r_free)
{
  EnumPropertyItem *items = nullptr;
  int totitem = 0;

  IMB_colormanagement_working_space_items_add(&items, &totitem);
  RNA_enum_item_end(&items, &totitem);

  *r_free = true;

  return items;
}

static void rna_MainColorspace_working_space_interop_id_get(PointerRNA *ptr, char *value)
{
  MainColorspace *main_colorspace = ptr->data_as<MainColorspace>();
  const ColorSpace *colorspace = IMB_colormanagement_space_get_named(
      main_colorspace->scene_linear_name);
  const auto interop_id = (colorspace) ? IMB_colormanagement_space_get_interop_id(colorspace) : "";
  strcpy(value, interop_id.c_str());
}

static int rna_MainColorspace_working_space_interop_id_length(PointerRNA *ptr)
{
  MainColorspace *main_colorspace = ptr->data_as<MainColorspace>();
  const ColorSpace *colorspace = IMB_colormanagement_space_get_named(
      main_colorspace->scene_linear_name);
  const auto interop_id = (colorspace) ? IMB_colormanagement_space_get_interop_id(colorspace) : "";
  return interop_id.size();
}

static bool rna_MainColorspace_is_missing_opencolorio_config_get(PointerRNA *ptr)
{
  MainColorspace *colorspace = ptr->data_as<MainColorspace>();
  return colorspace->is_missing_opencolorio_config;
}

static bool rna_MainColorspace_is_failed_opencolorio_config_get(PointerRNA *ptr)
{
  MainColorspace *colorspace = ptr->data_as<MainColorspace>();
  return colorspace->is_failed_opencolorio_config;
}

static PointerRNA rna_Main_blender_project_get(PointerRNA *ptr)
{
  Main *bmain = reinterpret_cast<Main *>(ptr->data);

  /* Needs to be the `write_callback` variant instead of `read_callback` because
   * `RNA_pointer_create_discrete()` expects a non-const pointer. */
  return BKE_blender_project_write_callback(bmain, [&](bke::BlenderProject *project) {
    return RNA_pointer_create_discrete(nullptr, RNA_BlenderProject, project);
  });
}

#  define RNA_MAIN_LISTBASE_FUNCS_DEF(_listbase_name, _id_code) \
    static void rna_Main_##_listbase_name##_begin(CollectionPropertyIterator *iter, \
                                                  PointerRNA *ptr) \
    { \
      rna_iterator_listbase_begin(iter, ptr, &((Main *)ptr->data)->_listbase_name, nullptr); \
    } \
    static bool rna_Main_##_listbase_name##_lookup_string( \
        PointerRNA *ptr, const char *key, PointerRNA *r_ptr) \
    { \
      Main *bmain = static_cast<Main *>(ptr->data); \
      ID *id = BKE_libblock_find_name(bmain, _id_code, key, std::nullopt); \
      if (id == nullptr) { \
        *r_ptr = {}; \
        return false; \
      } \
      *r_ptr = RNA_id_pointer_create(id); \
      return true; \
    }

RNA_MAIN_LISTBASE_FUNCS_DEF(actions, ID_AC)
RNA_MAIN_LISTBASE_FUNCS_DEF(armatures, ID_AR)
RNA_MAIN_LISTBASE_FUNCS_DEF(brushes, ID_BR)
RNA_MAIN_LISTBASE_FUNCS_DEF(cachefiles, ID_CF)
RNA_MAIN_LISTBASE_FUNCS_DEF(cameras, ID_CA)
RNA_MAIN_LISTBASE_FUNCS_DEF(collections, ID_GR)
RNA_MAIN_LISTBASE_FUNCS_DEF(curves, ID_CU_LEGACY)
RNA_MAIN_LISTBASE_FUNCS_DEF(fonts, ID_VF)
RNA_MAIN_LISTBASE_FUNCS_DEF(gpencils, ID_GD_LEGACY)
RNA_MAIN_LISTBASE_FUNCS_DEF(grease_pencils, ID_GP)
RNA_MAIN_LISTBASE_FUNCS_DEF(hair_curves, ID_CV)
RNA_MAIN_LISTBASE_FUNCS_DEF(images, ID_IM)
RNA_MAIN_LISTBASE_FUNCS_DEF(lattices, ID_LT)
RNA_MAIN_LISTBASE_FUNCS_DEF(libraries, ID_LI)
RNA_MAIN_LISTBASE_FUNCS_DEF(lightprobes, ID_LP)
RNA_MAIN_LISTBASE_FUNCS_DEF(lights, ID_LA)
RNA_MAIN_LISTBASE_FUNCS_DEF(linestyles, ID_LS)
RNA_MAIN_LISTBASE_FUNCS_DEF(masks, ID_MSK)
RNA_MAIN_LISTBASE_FUNCS_DEF(materials, ID_MA)
RNA_MAIN_LISTBASE_FUNCS_DEF(meshes, ID_ME)
RNA_MAIN_LISTBASE_FUNCS_DEF(metaballs, ID_MB)
RNA_MAIN_LISTBASE_FUNCS_DEF(movieclips, ID_MC)
RNA_MAIN_LISTBASE_FUNCS_DEF(nodetrees, ID_NT)
RNA_MAIN_LISTBASE_FUNCS_DEF(objects, ID_OB)
RNA_MAIN_LISTBASE_FUNCS_DEF(paintcurves, ID_PC)
RNA_MAIN_LISTBASE_FUNCS_DEF(palettes, ID_PAL)
RNA_MAIN_LISTBASE_FUNCS_DEF(particles, ID_PA)
RNA_MAIN_LISTBASE_FUNCS_DEF(pointclouds, ID_PT)
RNA_MAIN_LISTBASE_FUNCS_DEF(scenes, ID_SCE)
RNA_MAIN_LISTBASE_FUNCS_DEF(screens, ID_SCR)
RNA_MAIN_LISTBASE_FUNCS_DEF(shapekeys, ID_KE)
RNA_MAIN_LISTBASE_FUNCS_DEF(sounds, ID_SO)
RNA_MAIN_LISTBASE_FUNCS_DEF(speakers, ID_SPK)
RNA_MAIN_LISTBASE_FUNCS_DEF(texts, ID_TXT)
RNA_MAIN_LISTBASE_FUNCS_DEF(textures, ID_TE)
RNA_MAIN_LISTBASE_FUNCS_DEF(volumes, ID_VO)
RNA_MAIN_LISTBASE_FUNCS_DEF(wm, ID_WM)
RNA_MAIN_LISTBASE_FUNCS_DEF(workspaces, ID_WS)
RNA_MAIN_LISTBASE_FUNCS_DEF(worlds, ID_WO)

#  undef RNA_MAIN_LISTBASE_FUNCS_DEF

static void rna_Main_version_get(PointerRNA *ptr, int *value)
{
  Main *bmain = static_cast<Main *>(ptr->data);
  value[0] = bmain->versionfile / 100;
  value[1] = bmain->versionfile % 100;
  value[2] = bmain->subversionfile;
}

static int rna_iterator_BlendData_all_ids_length(PointerRNA *ptr)
{
  Main &bmain = *static_cast<Main *>(ptr->data);

  MainAllIDsIterator internal_iter{bmain};
  return int(internal_iter.size());
}

static void rna_iterator_BlendData_all_ids_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Main &bmain = *static_cast<Main *>(ptr->data);

  iter->parent = *ptr;
  MainAllIDsIterator *internal_iter = MEM_new<MainAllIDsIterator>(__func__, bmain);
  iter->internal.custom = internal_iter;
  iter->valid = (*internal_iter != internal_iter->end());
}

static void rna_iterator_BlendData_all_ids_next(CollectionPropertyIterator *iter)
{
  MainAllIDsIterator *internal_iter = static_cast<MainAllIDsIterator *>(iter->internal.custom);
  (*internal_iter)++;
  iter->valid = (*internal_iter != internal_iter->end());
}

static void rna_iterator_BlendData_all_ids_end(CollectionPropertyIterator *iter)
{
  MainAllIDsIterator *internal_iter = static_cast<MainAllIDsIterator *>(iter->internal.custom);
  MEM_delete(internal_iter);
  iter->internal.custom = nullptr;
}

static PointerRNA rna_iterator_BlendData_all_ids_get(CollectionPropertyIterator *iter)
{
  MainAllIDsIterator *internal_iter = static_cast<MainAllIDsIterator *>(iter->internal.custom);
  ID &id = **internal_iter;
  return RNA_id_pointer_create(&id);
}

#  ifdef UNIT_TEST

static PointerRNA rna_Test_test_get(PointerRNA *ptr)
{
  PointerRNA ret = *ptr;
  ret.type = RNA_Test;

  return ret;
}

#  endif

}  // namespace blender

#else

namespace blender {

/* local convenience types */
using CollectionDefFunc = void(BlenderRNA *brna, PropertyRNA *cprop);

struct MainCollectionDef {
  const char *identifier;
  const char *type;
  const char *iter_begin;
  const char *lookup_string;
  const char *name;
  const char *description;
  CollectionDefFunc *func;
};

static void rna_def_main_colorspace(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = RNA_def_struct(brna, "BlendFileColorspace", nullptr);
  RNA_def_struct_ui_text(srna,
                         "Blend-File Color Space",
                         "Information about the color space used for data-blocks in a blend file");

  prop = RNA_def_property(srna, "working_space", PROP_ENUM, PROP_NONE);
  RNA_def_property_flag(prop, PROP_ENUM_NO_CONTEXT);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_enum_items(prop, rna_enum_dummy_NULL_items);
  RNA_def_property_ui_text(prop,
                           "Working Space",
                           "Color space used for all scene linear colors in this file, and "
                           "for compositing, shader and geometry nodes processing");
  RNA_def_property_translation_context(prop, BLT_I18NCONTEXT_COLOR_MANAGEMENT);
  RNA_def_property_enum_funcs(prop,
                              "rna_MainColorspace_working_space_get",
                              nullptr,
                              "rna_MainColorspace_working_space_itemf");

  prop = RNA_def_property(srna, "working_space_interop_id", PROP_STRING, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_ui_text(
      prop,
      "Working Space Interop ID",
      "Unique identifier for common color spaces, as defined by the Color Interop Forum. May be "
      "empty if there is no interop ID for the working space. Common values are lin_rec709_scene, "
      "lin_rec2020_scene and lin_ap1_scene (for ACEScg)");
  RNA_def_property_string_funcs(prop,
                                "rna_MainColorspace_working_space_interop_id_get",
                                "rna_MainColorspace_working_space_interop_id_length",
                                nullptr);
  prop = RNA_def_property(srna, "is_missing_opencolorio_config", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_boolean_funcs(
      prop, "rna_MainColorspace_is_missing_opencolorio_config_get", nullptr);
  RNA_def_property_ui_text(prop,
                           "Missing OpenColorIO Configuration",
                           "A color space, view or display was not found, which likely means the "
                           "OpenColorIO config used to create this blend file is missing");

  prop = RNA_def_property(srna, "is_failed_opencolorio_config", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_boolean_funcs(
      prop, "rna_MainColorspace_is_failed_opencolorio_config_get", nullptr);
  RNA_def_property_ui_text(
      prop, "Failed OpenColorIO Configuration", "The requested OpenColorIO config failed to load");

  prop = RNA_def_property(srna, "ocio_config_path", PROP_STRING, PROP_FILEPATH);
  RNA_def_property_string_maxlength(prop, FILE_MAX);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_string_funcs(prop,
                                "rna_MainColorspace_ocio_config_path_get",
                                "rna_MainColorspace_ocio_config_path_length",
                                nullptr);
  RNA_def_property_ui_text(prop,
                           "OpenColorIO Configuration",
                           "File path or URI of the OpenColorIO configuration currently in use");

  prop = RNA_def_property(srna, "ocio_config_source", PROP_ENUM, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_enum_items(prop, rna_enum_ocio_config_source_items);
  RNA_def_property_enum_funcs(prop, "rna_MainColorspace_ocio_config_source_get", nullptr, nullptr);
  RNA_def_property_ui_text(
      prop, "OpenColorIO Configuration Source", "Where the OpenColorIO configuration came from");
}

void RNA_def_main(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Plural must match ID-types in `readblenentry.cc`. */
  MainCollectionDef lists[] = {
      {"cameras",
       "Camera",
       "rna_Main_cameras_begin",
       "rna_Main_cameras_lookup_string",
       "Cameras",
       "Camera data-blocks",
       RNA_def_main_cameras},
      {"scenes",
       "Scene",
       "rna_Main_scenes_begin",
       "rna_Main_scenes_lookup_string",
       "Scenes",
       "Scene data-blocks",
       RNA_def_main_scenes},
      {"objects",
       "Object",
       "rna_Main_objects_begin",
       "rna_Main_objects_lookup_string",
       "Objects",
       "Object data-blocks",
       RNA_def_main_objects},
      {"materials",
       "Material",
       "rna_Main_materials_begin",
       "rna_Main_materials_lookup_string",
       "Materials",
       "Material data-blocks",
       RNA_def_main_materials},
      {"node_groups",
       "NodeTree",
       "rna_Main_nodetrees_begin",
       "rna_Main_nodetrees_lookup_string",
       "Node Groups",
       "Node group data-blocks",
       RNA_def_main_node_groups},
      {"meshes",
       "Mesh",
       "rna_Main_meshes_begin",
       "rna_Main_meshes_lookup_string",
       "Meshes",
       "Mesh data-blocks",
       RNA_def_main_meshes},
      {"lights",
       "Light",
       "rna_Main_lights_begin",
       "rna_Main_lights_lookup_string",
       "Lights",
       "Light data-blocks",
       RNA_def_main_lights},
      {"libraries",
       "Library",
       "rna_Main_libraries_begin",
       "rna_Main_libraries_lookup_string",
       "Libraries",
       "Library data-blocks",
       RNA_def_main_libraries},
      {"screens",
       "Screen",
       "rna_Main_screens_begin",
       "rna_Main_screens_lookup_string",
       "Screens",
       "Screen data-blocks",
       RNA_def_main_screens},
      {"window_managers",
       "WindowManager",
       "rna_Main_wm_begin",
       "rna_Main_wm_lookup_string",
       "Window Managers",
       "Window manager data-blocks",
       RNA_def_main_window_managers},
      {"images",
       "Image",
       "rna_Main_images_begin",
       "rna_Main_images_lookup_string",
       "Images",
       "Image data-blocks",
       RNA_def_main_images},
      {"lattices",
       "Lattice",
       "rna_Main_lattices_begin",
       "rna_Main_lattices_lookup_string",
       "Lattices",
       "Lattice data-blocks",
       RNA_def_main_lattices},
      {"curves",
       "Curve",
       "rna_Main_curves_begin",
       "rna_Main_curves_lookup_string",
       "Curves",
       "Curve data-blocks",
       RNA_def_main_curves},
      {"metaballs",
       "MetaBall",
       "rna_Main_metaballs_begin",
       "rna_Main_metaballs_lookup_string",
       "Metaballs",
       "Metaball data-blocks",
       RNA_def_main_metaballs},
      {"fonts",
       "VectorFont",
       "rna_Main_fonts_begin",
       "rna_Main_fonts_lookup_string",
       "Vector Fonts",
       "Vector font data-blocks",
       RNA_def_main_fonts},
      {"textures",
       "Texture",
       "rna_Main_textures_begin",
       "rna_Main_textures_lookup_string",
       "Textures",
       "Texture data-blocks",
       RNA_def_main_textures},
      {"brushes",
       "Brush",
       "rna_Main_brushes_begin",
       "rna_Main_brushes_lookup_string",
       "Brushes",
       "Brush data-blocks",
       RNA_def_main_brushes},
      {"worlds",
       "World",
       "rna_Main_worlds_begin",
       "rna_Main_worlds_lookup_string",
       "Worlds",
       "World data-blocks",
       RNA_def_main_worlds},
      {"collections",
       "Collection",
       "rna_Main_collections_begin",
       "rna_Main_collections_lookup_string",
       "Collections",
       "Collection data-blocks",
       RNA_def_main_collections},
      {"shape_keys",
       "Key",
       "rna_Main_shapekeys_begin",
       "rna_Main_shapekeys_lookup_string",
       "Shape Keys",
       "Shape Key data-blocks",
       nullptr},
      {"texts",
       "Text",
       "rna_Main_texts_begin",
       "rna_Main_texts_lookup_string",
       "Texts",
       "Text data-blocks",
       RNA_def_main_texts},
      {"speakers",
       "Speaker",
       "rna_Main_speakers_begin",
       "rna_Main_speakers_lookup_string",
       "Speakers",
       "Speaker data-blocks",
       RNA_def_main_speakers},
      {"sounds",
       "Sound",
       "rna_Main_sounds_begin",
       "rna_Main_sounds_lookup_string",
       "Sounds",
       "Sound data-blocks",
       RNA_def_main_sounds},
      {"armatures",
       "Armature",
       "rna_Main_armatures_begin",
       "rna_Main_armatures_lookup_string",
       "Armatures",
       "Armature data-blocks",
       RNA_def_main_armatures},
      {"actions",
       "Action",
       "rna_Main_actions_begin",
       "rna_Main_actions_lookup_string",
       "Actions",
       "Action data-blocks",
       RNA_def_main_actions},
      {"particles",
       "ParticleSettings",
       "rna_Main_particles_begin",
       "rna_Main_particles_lookup_string",
       "Particles",
       "Particle data-blocks",
       RNA_def_main_particles},
      {"palettes",
       "Palette",
       "rna_Main_palettes_begin",
       "rna_Main_palettes_lookup_string",
       "Palettes",
       "Palette data-blocks",
       RNA_def_main_palettes},
      {"annotations",
       "Annotation",
       "rna_Main_gpencils_begin",
       "rna_Main_gpencils_lookup_string",
       "Annotation",
       "Annotation data-blocks (legacy Grease Pencil)",
       RNA_def_main_annotations},
      {"grease_pencils",
       "GreasePencil",
       "rna_Main_grease_pencils_begin",
       "rna_Main_grease_pencils_lookup_string",
       "Grease Pencil",
       "Grease Pencil data-blocks",
       RNA_def_main_grease_pencil},
      {"movieclips",
       "MovieClip",
       "rna_Main_movieclips_begin",
       "rna_Main_movieclips_lookup_string",
       "Movie Clips",
       "Movie Clip data-blocks",
       RNA_def_main_movieclips},
      {"masks",
       "Mask",
       "rna_Main_masks_begin",
       "rna_Main_masks_lookup_string",
       "Masks",
       "Masks data-blocks",
       RNA_def_main_masks},
      {"linestyles",
       "FreestyleLineStyle",
       "rna_Main_linestyles_begin",
       "rna_Main_linestyles_lookup_string",
       "Line Styles",
       "Line Style data-blocks",
       RNA_def_main_linestyles},
      {"cache_files",
       "CacheFile",
       "rna_Main_cachefiles_begin",
       "rna_Main_cachefiles_lookup_string",
       "Cache Files",
       "Cache Files data-blocks",
       RNA_def_main_cachefiles},
      {"paint_curves",
       "PaintCurve",
       "rna_Main_paintcurves_begin",
       "rna_Main_paintcurves_lookup_string",
       "Paint Curves",
       "Paint Curves data-blocks",
       RNA_def_main_paintcurves},
      {"workspaces",
       "WorkSpace",
       "rna_Main_workspaces_begin",
       "rna_Main_workspaces_lookup_string",
       "Workspaces",
       "Workspace data-blocks",
       RNA_def_main_workspaces},
      {"lightprobes",
       "LightProbe",
       "rna_Main_lightprobes_begin",
       "rna_Main_lightprobes_lookup_string",
       "Light Probes",
       "Light Probe data-blocks",
       RNA_def_main_lightprobes},
      /**
       * \note The name `hair_curves` is chosen to be different than `curves`,
       * but they are generic curve data-blocks, not just for hair.
       */
      {"hair_curves",
       "Curves",
       "rna_Main_hair_curves_begin",
       "rna_Main_hair_curves_lookup_string",
       "Hair Curves",
       "Hair curve data-blocks",
       RNA_def_main_hair_curves},
      {"pointclouds",
       "PointCloud",
       "rna_Main_pointclouds_begin",
       "rna_Main_pointclouds_lookup_string",
       "Point Clouds",
       "Point cloud data-blocks",
       RNA_def_main_pointclouds},
      {"volumes",
       "Volume",
       "rna_Main_volumes_begin",
       "rna_Main_volumes_lookup_string",
       "Volumes",
       "Volume data-blocks",
       RNA_def_main_volumes},
      {nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr},
  };

  int i;

  srna = RNA_def_struct(brna, "BlendData", nullptr);
  RNA_def_struct_ui_text(srna,
                         "Blend-File Data",
                         "Main data structure representing a .blend file and all its data-blocks");
  RNA_def_struct_ui_icon(srna, ICON_BLENDER);

  prop = RNA_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  RNA_def_property_string_maxlength(prop, FILE_MAX);
  RNA_def_property_string_funcs(
      prop, "rna_Main_filepath_get", "rna_Main_filepath_length", nullptr);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_ui_text(prop, "Filename", "Path to the .blend file");

  prop = RNA_def_property(srna, "is_dirty", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_boolean_funcs(prop, "rna_Main_is_dirty_get", nullptr);
  RNA_def_property_ui_text(
      prop, "File Has Unsaved Changes", "Have recent edits been saved to disk");

  prop = RNA_def_property(srna, "is_saved", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_boolean_funcs(prop, "rna_Main_is_saved_get", nullptr);
  RNA_def_property_ui_text(
      prop, "File is Saved", "Has the current session been saved to disk as a .blend file");

  prop = RNA_def_property(srna, "use_autopack", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_funcs(prop, "rna_Main_use_autopack_get", "rna_Main_use_autopack_set");
  RNA_def_property_ui_text(
      prop, "Use Auto-Pack", "Automatically pack all external data into .blend file");

  prop = RNA_def_int_vector(srna,
                            "version",
                            3,
                            nullptr,
                            0,
                            INT_MAX,
                            "Version",
                            "File format version the .blend file was saved with",
                            0,
                            INT_MAX);
  RNA_def_property_int_funcs(prop, "rna_Main_version_get", nullptr, nullptr);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_flag(prop, PROP_THICK_WRAP);

  for (i = 0; lists[i].name; i++) {
    prop = RNA_def_property(srna, lists[i].identifier, PROP_COLLECTION, PROP_NONE);
    RNA_def_property_struct_type(prop, lists[i].type);
    RNA_def_property_collection_funcs(prop,
                                      lists[i].iter_begin,
                                      "rna_iterator_listbase_next",
                                      "rna_iterator_listbase_end",
                                      "rna_iterator_listbase_get",
                                      nullptr,
                                      nullptr,
                                      lists[i].lookup_string,
                                      nullptr);
    RNA_def_property_ui_text(prop, lists[i].name, lists[i].description);

    /* collection functions */
    CollectionDefFunc *func = lists[i].func;
    if (func) {
      func(brna, prop);
    }
  }

  rna_def_main_colorspace(brna);

  prop = RNA_def_property(srna, "colorspace", PROP_POINTER, PROP_NONE);
  RNA_def_property_flag(prop, PROP_NEVER_NULL);
  RNA_def_property_struct_type(prop, "BlendFileColorspace");
  RNA_def_property_pointer_funcs(prop, "rna_Main_colorspace_get", nullptr, nullptr, nullptr);
  RNA_def_property_ui_text(
      prop,
      "Color Space",
      "Information about the color space used for data-blocks in a blend file");

  prop = RNA_def_property(srna, "all_ids", PROP_COLLECTION, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_override_clear_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  RNA_def_property_struct_type(prop, "ID");
  RNA_def_property_collection_funcs(prop,
                                    "rna_iterator_BlendData_all_ids_begin",
                                    "rna_iterator_BlendData_all_ids_next",
                                    "rna_iterator_BlendData_all_ids_end",
                                    "rna_iterator_BlendData_all_ids_get",
                                    "rna_iterator_BlendData_all_ids_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  // app-name: Python API reference text about the Blender data model (bpy.data)
  RNA_def_property_ui_text(
      prop,
      "All Data-Blocks",
      "Read-only list of all IDs listed in Blender data-base. Warning: Order is not guaranteed "
      "and should be considered an internal implementation detail");

  prop = RNA_def_property(srna, "project", PROP_POINTER, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_struct_type(prop, "BlenderProject");
  RNA_def_property_pointer_funcs(prop, "rna_Main_blender_project_get", nullptr, nullptr, nullptr);
  RNA_def_property_ui_text(prop, "Project", "The currently active Blender project, if any");
  RNA_def_property_translation_context(prop, BLT_I18NCONTEXT_EDITOR_PREFERENCES);

  RNA_api_main(srna);

#  ifdef UNIT_TEST

  RNA_define_verify_sdna(0);

  prop = RNA_def_property(srna, "test", PROP_POINTER, PROP_NONE);
  RNA_def_property_struct_type(prop, "Test");
  RNA_def_property_pointer_funcs(prop, "rna_Test_test_get", nullptr, nullptr, nullptr);

  RNA_define_verify_sdna(1);

#  endif
}

}  // namespace blender

#endif
