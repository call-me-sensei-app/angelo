#ifndef MESH_TO_GROOM_C_API_H
#define MESH_TO_GROOM_C_API_H

#include <float.h>
#include <stddef.h>
#include <stdint.h>

#define MTG_ABI_VERSION 101u  /* 64-bit little-endian ABI */
#define MTG_INVALID_ID (-1)
#define MTG_MAX_MACRO_LOCKS 32768u
#define MTG_SCALP_INPUT_V1_VERSION 1u
#define MTG_SCALP_FLAG_FLIP_NORMALS (1u << 0)

#if UINTPTR_MAX != UINT64_MAX && !defined(__EMSCRIPTEN__)
#  error "mesh_to_groom ABI 101 requires 64-bit pointers"
#endif

#if defined(_WIN32)
#  if defined(MTG_BUILD_DLL)
#    define MTG_API __declspec(dllexport)
#  else
#    define MTG_API __declspec(dllimport)
#  endif
#  define MTG_CALL __cdecl
#else
#  define MTG_API __attribute__((visibility("default")))
#  define MTG_CALL
#endif

#ifdef __cplusplus
#  define MTG_NOEXCEPT noexcept
extern "C" {
#else
#  define MTG_NOEXCEPT
#endif

typedef int32_t MtgStatus;
enum {
    MTG_OK = 0,
    MTG_INVALID_ARGUMENT = 1,
    MTG_ABI_MISMATCH = 2,
    MTG_LIMIT_EXCEEDED = 3,
    MTG_AMBIGUOUS_FRONT = 4,
    MTG_NO_GROOM = 5,
    MTG_OUT_OF_MEMORY = 6,
    MTG_INTERNAL_ERROR = 7
};

typedef uint32_t MtgFrontAxis;
enum {
    MTG_FRONT_AUTO = 0,
    MTG_FRONT_POS_X = 1,
    MTG_FRONT_NEG_X = 2,
    MTG_FRONT_POS_Y = 3,
    MTG_FRONT_NEG_Y = 4
};

typedef uint32_t MtgPartingMode;
enum {
    MTG_PART_AUTO = 0,
    MTG_PART_CENTER = 1,
    MTG_PART_LEFT = 2,  /* positive canonical Y */
    MTG_PART_RIGHT = 3, /* negative canonical Y */
    MTG_PART_WHORL = 4
};

typedef uint32_t MtgFlowPrecision;
enum {
    MTG_FLOW_AUTO = 0,
    MTG_FLOW_COARSE = 1,
    MTG_FLOW_STANDARD = 2,
    MTG_FLOW_FINE = 3
};

typedef uint32_t MtgColorDomain;
enum { MTG_COLOR_NONE = 0, MTG_COLOR_VERTEX = 1, MTG_COLOR_CORNER = 2 };

typedef uint32_t MtgTextureEncoding;
enum { MTG_RGB_LINEAR = 0, MTG_RGB_SRGB = 1, MTG_RGB_NORMAL_GL = 2 };

typedef uint32_t MtgTextureRowOrder;
enum { MTG_ROW_V0_FIRST = 0, MTG_ROW_V1_FIRST = 1 };

typedef uint32_t MtgTextureWrap;
enum { MTG_WRAP_REPEAT = 0, MTG_WRAP_CLAMP = 1, MTG_WRAP_MIRROR = 2, MTG_WRAP_CLIP = 3 };

enum { MTG_LAYER_UNDERCOAT = 0, MTG_LAYER_BODY = 1, MTG_LAYER_CANOPY = 2, MTG_LAYER_HALO = 3 };
enum { MTG_TIER_BODY = 0, MTG_TIER_CHEEK = 1, MTG_TIER_FRINGE = 2 };
enum { MTG_UPDO_CAP = 0, MTG_UPDO_COIL = 1, MTG_UPDO_PLAIT = 2, MTG_UPDO_TEMPLE = 3, MTG_UPDO_LOCK = 4 };

#pragma pack(push, 8)

/* Caller-owned interleaved RGBA32F, with optional padding between rows. A zero
 * stride means width * 16 bytes. byte_count must cover the last texel. Both
 * pixels and effective stride must be float-aligned. Width and height are > 0.
 *
 * UV has +V up. Row order controls storage only. Texel centers are
 * ((i + .5)/width, (j + .5)/height) in the bottom-up grid. Wrap is per axis.
 * CLIP gives transparent black outside the image. Decode sRGB texels before
 * color interpolation. NormalGL is non-color data with RGB in [0,1], decoded
 * as 2*RGB-1 in tangent (+U,+V,+N) space. It supplies flow cues. Mesh winding
 * supplies geometric normals. For hair-card input, BaseColor A is effective
 * linear opacity (1 if unused). NormalGL alpha is ignored. */
typedef struct MtgTextureView {
    uint32_t struct_size; /* sizeof(MtgTextureView) */
    uint32_t width;
    uint32_t height;
    MtgTextureRowOrder row_order;
    uint64_t row_stride_bytes;
    uint64_t byte_count;
    const float* pixels_rgba;
    MtgTextureEncoding encoding;
    MtgTextureWrap wrap_u;
    MtgTextureWrap wrap_v;
    uint32_t reserved; /* zero */
} MtgTextureView;

typedef struct MtgMaterialView {
    const MtgTextureView* base_color; /* optional LINEAR or SRGB */
    const MtgTextureView* normal_gl;  /* optional NORMAL_GL */
    float base_color_linear_rgb[3];
    uint32_t reserved; /* zero */
} MtgMaterialView;

/* Evaluated Blender world geometry, +Z up, in Blender units (BU). The caller
 * bakes matrix_world once. Preserve outward winding by swapping corners of
 * reflected transforms, including the associated UV and corner-color data.
 * Indices, UVs, and colors refer to the same evaluated loop_triangles order.
 * No Blender or Python object pointers cross this boundary.
 *
 * Pointers are borrowed read-only for the synchronous solve. Scalar buffers
 * are native-endian and contiguous, with the exact lengths below. Counts and
 * indices are nonnegative, with 3 * triangle_count <= INT32_MAX and
 * vertex_count <= INT32_MAX. Degenerate faces retain their input indices and
 * are excluded from queries. BaseColor requires triangle_uv. NormalGL uses
 * normal_triangle_uv when present and triangle_uv otherwise. With neither UV
 * buffer, both images are skipped. The caller supplies UVs and material slots
 * that match the evaluated mesh. The caller also guarantees buffer bounds.
 *
 * Color precedence is valid BaseColor sample, then scene-linear vertex/corner
 * color, then material constant, then config fallback. Empty material tables
 * use null pointers. A single material can omit triangle_material_slot.
 * A slot of -1 means no material. All other slots index the material table. */
typedef struct MtgInputMesh {
    uint32_t struct_size; /* sizeof(MtgInputMesh) */
    uint32_t abi_version; /* MTG_ABI_VERSION */
    uint32_t vertex_count;
    uint32_t triangle_count;
    const float* positions_xyz;         /* 3 * vertex_count, required */
    const int32_t* triangle_indices;    /* 3 * triangle_count, required */
    const float* triangle_uv;           /* 6 * triangle_count or NULL */
    const float* normal_triangle_uv;    /* 6 * triangle_count or NULL */
    const float* colors_rgba;           /* 4 * vertex_count or 12 * triangle_count */
    const MtgMaterialView* materials;   /* material_count or NULL */
    const int32_t* triangle_material_slot; /* triangle_count or NULL */
    uint32_t material_count;
    MtgColorDomain color_domain;        /* NONE requires colors_rgba == NULL */
} MtgInputMesh;

/* Optional root surface in the same world space as the source. Positions,
 * indices and face-corner triangle_uv are used; material/color data is ignored.
 * A mask has one byte per original triangle (0 = exclude, 1 = include).
 * Mesh, mask and their buffers are borrowed only until the solve returns.
 * Apply object transforms and their winding parity before passing the mesh.
 * FLIP_NORMALS reverses the resolved winding and its corner order. */
typedef struct MtgScalpInputV1 {
    uint32_t struct_size; /* sizeof(MtgScalpInputV1) */
    uint32_t version;     /* MTG_SCALP_INPUT_V1_VERSION */
    const MtgInputMesh* mesh;
    uint32_t face_mask_count;
    uint32_t flags;
    const uint8_t* face_mask; /* NULL with zero count selects all faces */
} MtgScalpInputV1;

/* NULL config selects the defaults below. A supplied config uses explicit
 * finite floats. Discrete modes, seed and auto budgets can be zero. Physical
 * lengths use meters_per_world_unit. At the default 1 m/BU, a fitted cranial
 * radius above 0.110 m indicates a normalized asset. Its groom lengths use a
 * 95 mm reference radius. This calibration does not change world geometry. */
typedef struct MtgSolveConfig {
    uint32_t struct_size; /* sizeof(MtgSolveConfig) */
    uint32_t abi_version; /* MTG_ABI_VERSION */
    MtgFrontAxis front_axis;       /* default AUTO. An ambiguous fit returns MTG_AMBIGUOUS_FRONT. */
    MtgPartingMode parting_mode;   /* default AUTO */
    uint32_t seed;                 /* default 519201 */
    uint32_t strand_count;         /* render curve budget including fills, excluding guides. 0 = default 64000. */
    uint32_t points_per_curve;     /* exterior station budget, default 32. 0 = default, or >= 3. */
    uint32_t max_macro_locks;      /* 0 = adaptive, bounded by MTG_MAX_MACRO_LOCKS. */
    uint32_t thread_count;        /* 0 = automatic. 1 = serial. */
    MtgFlowPrecision flow_precision; /* default AUTO */
    double meters_per_world_unit; /* > 0, default 1.0 */
    float root_radius_mm;         /* > 0, default 0.108 */
    float tip_radius_mm;          /* > 0 and <= root_radius_mm, default 0.028 */
    float volume_loft;            /* [0.3, 2], default 1.0 */
    float scalp_inset_ratio;      /* [0, 1), default 0.022, fraction of fitted head scale */
    float head_clearance_mm;      /* >= 0, default 1.5, at non-pin points subject to clearance */
    float depth_step_mm;           /* > 0, default 2.5 physical mm along canonical +X */
    float fallback_color_linear_rgb[3]; /* [0,1], default {0.0033, 0.0024, 0.0027} */
    uint32_t reserved;            /* zero */
    const MtgInputMesh* head_mesh; /* optional barrier in the same world space, geometry only */
} MtgSolveConfig;

/* With f = selected world forward, z = (0,0,1), l = z cross f and R = [f l z]
 * (columns), p_canonical = transpose(R)*(p_world-origin_world)/scale.
 * p_world = origin_world + R*(scale*p_canonical). Directions only rotate.
 * Canonical is right-handed, +X forward, +Z up, +Y toward the left part.
 * Output buffers ALREADY use world coordinates. The frame is diagnostic. */
typedef struct MtgCanonicalFrame {
    double origin_world[3];
    double world_units_per_canonical_unit; /* scale above, positive */
    MtgFrontAxis front_axis; /* one of POS_X, NEG_X, POS_Y, NEG_Y */
    float front_confidence; /* [0,1], 1 for an explicit axis */
} MtgCanonicalFrame;

/* The first eight fields count input geometry and mutually exclusive face
 * classifications. active_triangle_count counts retained exterior triangles.
 * Attached and posterior undercoat curves are subsets of render_curve_count.
 * Timings are elapsed milliseconds. Surface support percentiles are unsigned
 * mm distances on source-supported exterior samples, or -1 for no samples. */
typedef struct MtgSolveStats {
    uint32_t input_vertex_count;
    uint32_t input_triangle_count;
    uint32_t active_triangle_count;
    uint32_t degenerate_triangle_count;
    uint32_t cavity_triangle_count;
    uint32_t mannequin_triangle_count;
    uint32_t neck_plug_triangle_count;
    uint32_t accessory_triangle_count;
    uint32_t feature_count;
    uint32_t macro_lock_count;
    uint32_t guide_curve_count;
    uint32_t render_curve_count;
    uint32_t attached_curve_count;
    uint32_t posterior_undercoat_curve_count;
    uint32_t opened_ahoge_count;
    uint32_t crown_bridge_curve_count;
    double elapsed_ms;
    double analysis_ms;
    double flow_ms;
    double trace_emit_ms;
    double postpass_ms;
    double bake_pack_ms;
    double surface_support_p50_mm;
    double surface_support_p90_mm;
} MtgSolveStats;

/* Optional to instantiate in Blender, always present on successful solve.
 * The scalp is a hidden binding surface, with the same BU/world space as
 * hair. Winding and vertex UVs are part of the root pin contract. */
typedef struct MtgScalpBuffers {
    uint32_t vertex_count;
    uint32_t triangle_count;
    const float* positions_xyz;      /* 3 * vertex_count */
    const int32_t* triangle_indices;  /* 3 * triangle_count */
    const float* vertex_uv;           /* 2 * vertex_count, UVMap */
} MtgScalpBuffers;

/* All curve/point arrays are non-null on success. Unused roles carry the
 * documented sentinels, or zero for unassigned blend/displacement channels.
 * Array rows use output order. The first stats.guide_curve_count rows are
 * authored, scalp-pinned guides. The remaining rows render. guide_curve_index
 * names a row in that prefix and each guide points to itself. Lock IDs
 * are stable within an unchanged solve.
 *
 * Head hair: lock_id is a motion group, dense in [0, macro_lock_count).
 * Several guides can share a lock. A render row inherits its donor's lock_id.
 * Facial hair: lock_id == guide_curve_index is the per-guide identity.
 * parent_lock_id is the macro center's guide index in [0, macro_lock_count),
 * shared by all members including the center itself. It groups scalp-pinned
 * fibers without attaching them. Both parent_u and parent_point_u remain -1.
 *
 * A legacy attached head detail has parent_lock_id == lock_id, guide_curve_index naming
 * that lock's guide, and parent_u in [0,1]. u is normalized cumulative length
 * along the guide's open rest polyline of control points. Other curves have
 * no attachment stations. Attached details have root_triangle = -1, root_uv =
 * (-1,-1), and zero barycentrics. Use each parent_point_u to locate a segment
 * and fraction on the rest guide. At pose time use the corresponding guide
 * station and rotate the detail's rest offset with the transported frame.
 * Use the same rest station after guide resampling or stretching. Only the
 * macro guide is pinned for an attached detail.
 *
 * A scalp root uses the indexed triangle in MtgScalpBuffers and barycentrics
 * in its original corner order, summing to one. Its first control and root_uv
 * are the barycentric interpolants of scalp position and UV. Current solves
 * pin all curves to the scalp. Head hair uses parent_lock_id = -1. root_uv backs
 * both surface_uv_coordinate and groom_root_uv. */
typedef struct MtgCurveBuffers {
    const int32_t* offsets;          /* curve_count + 1, starts at 0 and ends at point_count */
    const float* root_uv;             /* 2 * curve_count */
    const int32_t* root_triangle;     /* xpbd_root_triangle */
    const float* root_barycentric;    /* 3 * curve_count, xpbd_root_barycentric */
    const int32_t* groom_guide;       /* 0 or 1 */
    const int32_t* lock_id;          /* head motion group or facial guide index */
    const int32_t* parent_lock_id;   /* facial macro center or head attachment parent */
    const float* parent_u;
    const int32_t* guide_curve_index; /* authored representative row in the guide prefix */
    const int32_t* volume_layer;      /* MTG_LAYER_* */
    const float* volume_depth;        /* [0,1], mean point depth. Legacy CURVE summary. */
    const uint8_t* feather_tip;       /* 0 or 1, Blender BOOLEAN */
    const float* density_key;         /* [0,1) */
    const float* flyaway_key;         /* [0,1) */
    const int32_t* source_component;  /* source provenance or -1 */
    const int32_t* attachment_component; /* source component at a tie/join or -1 */
    const int32_t* foreground_tier;    /* MTG_TIER_* */
    const int32_t* updo_region;        /* MTG_UPDO_* or -1 */
    const int32_t* braid_bundle;       /* bundle ID or -1 */
    const int32_t* scalp_gather_end;    /* local index where the scalp gather departs */
} MtgCurveBuffers;

/* Consecutive root-to-tip points. Every curve has >= 2 distinct consecutive
 * controls and is open. *_xyz fields are point_count * 3. Other fields hold
 * point_count values, except source_color_rgba (point_count * 4). Distances
 * and displacements use BU. XYZ vectors use world axes. surf_normal_xyz is
 * the unit normal of the geometric support frame. On volumetric ribbons
 * this frame is transported from the measured source cross-section.
 * ribbon_normal_xyz is a signed loft displacement used by GN. The scalar
 * depth is 0 at the interior and 1 at the outer side of the measured slab. */
typedef struct MtgPointBuffers {
    const float* positions_xyz;
    const float* radius;               /* strictly positive radius, groom_width = 2*radius.
                                          v0.2 core prefix: radius < 0.01 * tip radius. */
    const float* source_color_rgba;    /* scene-linear RGBA, alpha 1. surface_color alias if needed. */
    const float* clump_offset_xyz;
    const float* finish_allowance;     /* nonnegative clearance budget */
    const float* ombre_factor;         /* [0,1] */
    const float* ribbon_spread_xyz;
    const float* ribbon_finish;        /* [0,1] */
    const float* ribbon_normal_xyz;
    const float* outward_allowance;    /* nonnegative outward clearance budget */
    const float* flyaway_gain;
    const float* volume_depth;         /* [0,1], authoritative Blender POINT attribute */
    const float* inner_ao;             /* [0,1], 1 = unattenuated */
    const float* surf_normal_xyz;
    const float* cav_eligible;         /* [0,1], posterior/cavity shader eligibility */
    const float* cav_3q;               /* [0,1], oblique inner cheek eligibility */
    const float* parent_point_u;      /* monotone on attached details, first == parent_u. Else -1. */
    const float* xpbd_bind_u;          /* [0,1] full-span master arc station */
} MtgPointBuffers;

typedef struct MtgOutputGroom {
    uint32_t struct_size; /* sizeof(MtgOutputGroom) */
    uint32_t abi_version; /* MTG_ABI_VERSION */
    uint32_t curve_count; /* both domains include authored guides, counts <= INT32_MAX */
    uint32_t point_count;
    void* owner;          /* opaque DLL allocation token */
    MtgCurveBuffers curves;
    MtgPointBuffers points;
    MtgScalpBuffers scalp;
    MtgCanonicalFrame frame;
    MtgSolveStats stats;
    const char* stats_json;       /* NUL-terminated UTF-8 object, shared output lifetime */
    uint32_t stats_json_byte_count; /* excludes terminating NUL */
    uint32_t reserved; /* zero */
} MtgOutputGroom;

/* Additive ABI-101 descriptors. Existing entry points and layouts are unchanged. */
typedef struct MtgCanonicalFrameV1 {
    double origin_world[3];
    double world_units_per_canonical_unit;
    MtgFrontAxis resolved_front_axis; /* POS_X, NEG_X, POS_Y or NEG_Y */
    float head_center[3];             /* canonical +X forward, +Z up */
    float skull_radius;
    float crown_center[3];
} MtgCanonicalFrameV1;

typedef struct MtgNeuralFlowPriorV1 {
    uint32_t struct_size; /* sizeof(MtgNeuralFlowPriorV1) */
    uint32_t flags;       /* Must be zero. */
    uint32_t face_count;  /* Source triangle count, including excluded faces. */
    float flow_min_confidence; /* <=0: .35 */
    float cut_threshold;       /* <=0: .50 */
    float flow_blend_weight;   /* <=0: .85 */
    const float* face_dir_canonical_xyz; /* 3 * face_count: finite vectors, zero = no direction. */
    const float* face_confidence;        /* face_count: finite values in [0,1]. */
    const float* halfedge_cut_prob;      /* 3 * face_count: [0,1], negative or nonfinite = use fallback. */
    /* Slot 3*f+k is opposite corner k, directed from (k+1)%3 to (k+2)%3. */
} MtgNeuralFlowPriorV1;

/* Facial axes 0..4 match MtgFrontAxis. +Z and -Z are facial-only choices. */
typedef uint32_t MtgFacialAxis;
enum { MTG_FACIAL_AXIS_POS_Z = 5, MTG_FACIAL_AXIS_NEG_Z = 6 };
enum {
    MTG_FACIAL_PRESET_AUTO = 0, MTG_FACIAL_PRESET_STUBBLE = 1,
    MTG_FACIAL_PRESET_SHORT_BEARD = 2, MTG_FACIAL_PRESET_FULL_BEARD = 3,
    MTG_FACIAL_PRESET_LONG_BEARD = 4
};
#define MTG_FACIAL_GROOM_V1_VERSION 1u
#define MTG_FACIAL_FLAG_FORCE_OPEN_SHELL (1u << 0)
#define MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME (1u << 1)
#define MTG_FACIAL_FLAG_REQUIRE_EXPLICIT_FRONT (1u << 2)

/* NULL config uses Short Beard, automatic scale/front and +Z up. Counts are
 * budgets, excluding guides from render_count. Clearance/spacing can lower
 * the actual counts. A zero count selects the preset default. */
typedef struct MtgFacialGroomConfig {
    uint32_t struct_size;
    uint32_t version;
    uint32_t preset;
    uint32_t flags;
    uint32_t guide_count;
    uint32_t render_count;
    uint32_t points_per_curve;
    uint32_t seed;                 /* 0 selects the default seed. */
    MtgFacialAxis forward_axis;    /* AUTO or signed world axis. */
    MtgFacialAxis up_axis;         /* 0 means +Z. Must be perpendicular to explicit forward. */
    uint32_t auto_scale_normalize; /* 1 fits facial width to .145 m, 0 starts at 1 m/BU. */
    uint32_t thread_count;         /* 0 automatic, 1 serial. */
    float length_scale;            /* Zero defaults to 1. */
    float density_scale;           /* Zero defaults to 1. Applies to render_count. */
    float width_scale;             /* Zero defaults to 1. */
    float launch_angle_deg;        /* Angle above local tangent, zero uses the preset. */
    float clump_strength;          /* [0,1]. */
    float frizz_strength;          /* [0,1]. */
    float curl_strength;           /* [0,1]. */
    float edge_feather;            /* [0,1]. */
    float mouth_setback;           /* Physical mm, 0 uses preset clearance. */
    float manual_scale_mult;       /* Multiplies effective m/BU, zero defaults to 1. */
    uint32_t reserved[2];          /* Both zero. */
    const MtgScalpInputV1* base_mesh; /* Optional borrowed skin, optional UVs/mask. */
    const MtgInputMesh* collider_mesh; /* Optional borrowed face/lips/neck barrier. */
} MtgFacialGroomConfig;

#pragma pack(pop)

/* Resolve the same source frame used by the solve (including AUTO and cranial fit).
 * On failure, *out_frame is unchanged. No allocation is returned. */
MTG_API int32_t MTG_CALL mtg_resolve_canonical_frame(const MtgInputMesh* source,
    const MtgSolveConfig* config, MtgCanonicalFrameV1* out_frame) MTG_NOEXCEPT;

/* Same ownership contract as mtg_solve_groom_ex. A NULL prior is identical to
 * that entry point. All three prior buffers are borrowed for the call only. */
MTG_API int32_t MTG_CALL mtg_solve_groom_with_prior(const MtgInputMesh* source,
    const MtgSolveConfig* config, const MtgScalpInputV1* scalp,
    const MtgNeuralFlowPriorV1* flow_prior, MtgOutputGroom* out) MTG_NOEXCEPT;

/* Check mtg_abi_version() before passing any structs. Initialize *out_groom
 * to zero and set its size and version. A successful solve publishes all
 * views together. A failure leaves a valid empty destination empty. A live
 * destination is rejected and remains valid. Bad struct headers are rejected
 * before fields beyond their size/version prefix are read.
 *
 * The DLL retains no pointers into the input/config after return. Output
 * buffers are immutable and owned by the originating DLL. Consume them before
 * mtg_free_groom and keep the DLL loaded until then. Keep one owning struct
 * per result and do not copy it or free any view individually. Solves may run
 * concurrently on distinct, independently owned outputs. */
MTG_API MtgStatus MTG_CALL mtg_solve_groom(const MtgInputMesh* source,
                                        const MtgSolveConfig* config,
                                        MtgOutputGroom* out_groom) MTG_NOEXCEPT;

/* Same ownership and output contract as mtg_solve_groom. NULL scalp, or a
 * valid descriptor with NULL mesh, NULL mask, zero count and zero flags, uses
 * Auto. For an explicit scalp, stats_json includes explicit_scalp_face_map:
 * one [input triangle, c0, c1, c2] row per output triangle, where ck names
 * the input corner corresponding to output corner k. */
MTG_API MtgStatus MTG_CALL mtg_solve_groom_ex(const MtgInputMesh* source,
                                            const MtgSolveConfig* config,
                                            const MtgScalpInputV1* scalp,
                                            MtgOutputGroom* out_groom) MTG_NOEXCEPT;

/* Same output ownership and empty-initialized ABI 101 header requirements as
 * mtg_solve_groom. Release through mtg_free_groom. Source is the isolated
 * facial groom sculpt. Explicit-skin face/corner provenance and actual facial
 * axes are in stats_json. All output geometry is in the original world space. */
MTG_API MtgStatus MTG_CALL mtg_solve_facial_groom_v1(const MtgInputMesh* source,
                                                   const MtgFacialGroomConfig* config,
                                                   MtgOutputGroom* out_groom) MTG_NOEXCEPT;

/* Releases one result via its originating DLL and clears all payload fields,
 * preserving a valid header. NULL, mismatched headers, and already empty
 * outputs are no-ops. Do not race a reader/solve/free on the same result. */
MTG_API void MTG_CALL mtg_free_groom(MtgOutputGroom* groom) MTG_NOEXCEPT;
MTG_API uint32_t MTG_CALL mtg_abi_version(void) MTG_NOEXCEPT;

/* Borrowed thread-local UTF-8 diagnostic, never NULL. Empty after a successful
 * solve. A pointer lasts until the next solve on that calling thread, thread
 * exit, or DLL unload, whichever comes first. Copy it if it must outlive that. */
MTG_API const char* MTG_CALL mtg_last_error(void) MTG_NOEXCEPT;

#ifdef __cplusplus
} /* extern "C" */
#  define MTG_STATIC_ASSERT(condition, text) static_assert(condition, text)
#  define MTG_ALIGNOF(type) alignof(type)
#else
#  define MTG_STATIC_ASSERT(condition, text) _Static_assert(condition, text)
#  define MTG_ALIGNOF(type) _Alignof(type)
#endif

#define MTG_LAYOUT(type, bytes, alignment) \
    MTG_STATIC_ASSERT(sizeof(type) == (bytes) && MTG_ALIGNOF(type) == (alignment), #type " layout")
#define MTG_OFFSET(type, field, bytes) \
    MTG_STATIC_ASSERT(offsetof(type, field) == (bytes), #type "." #field " offset")

MTG_LAYOUT(int32_t, 4, 4);
MTG_LAYOUT(uint32_t, 4, 4);
MTG_LAYOUT(uint64_t, 8, 8);
MTG_LAYOUT(float, 4, 4);
MTG_LAYOUT(double, 8, 8);
MTG_STATIC_ASSERT(FLT_RADIX == 2 && FLT_MANT_DIG == 24 && FLT_MAX_EXP == 128 &&
                  DBL_MANT_DIG == 53 && DBL_MAX_EXP == 1024, "ABI 101 requires binary32/binary64");

MTG_OFFSET(MtgFacialGroomConfig, struct_size, 0);
MTG_OFFSET(MtgFacialGroomConfig, version, 4);
MTG_OFFSET(MtgFacialGroomConfig, preset, 8);
MTG_OFFSET(MtgFacialGroomConfig, flags, 12);
MTG_OFFSET(MtgFacialGroomConfig, guide_count, 16);
MTG_OFFSET(MtgFacialGroomConfig, render_count, 20);
MTG_OFFSET(MtgFacialGroomConfig, points_per_curve, 24);
MTG_OFFSET(MtgFacialGroomConfig, seed, 28);
MTG_OFFSET(MtgFacialGroomConfig, forward_axis, 32);
MTG_OFFSET(MtgFacialGroomConfig, up_axis, 36);
MTG_OFFSET(MtgFacialGroomConfig, auto_scale_normalize, 40);
MTG_OFFSET(MtgFacialGroomConfig, thread_count, 44);
MTG_OFFSET(MtgFacialGroomConfig, length_scale, 48);
MTG_OFFSET(MtgFacialGroomConfig, density_scale, 52);
MTG_OFFSET(MtgFacialGroomConfig, width_scale, 56);
MTG_OFFSET(MtgFacialGroomConfig, launch_angle_deg, 60);
MTG_OFFSET(MtgFacialGroomConfig, clump_strength, 64);
MTG_OFFSET(MtgFacialGroomConfig, frizz_strength, 68);
MTG_OFFSET(MtgFacialGroomConfig, curl_strength, 72);
MTG_OFFSET(MtgFacialGroomConfig, edge_feather, 76);
MTG_OFFSET(MtgFacialGroomConfig, mouth_setback, 80);
MTG_OFFSET(MtgFacialGroomConfig, manual_scale_mult, 84);
MTG_OFFSET(MtgFacialGroomConfig, reserved, 88);
MTG_OFFSET(MtgFacialGroomConfig, base_mesh, 96);
#if UINTPTR_MAX == UINT64_MAX
MTG_LAYOUT(MtgFacialGroomConfig, 112, 8);
MTG_OFFSET(MtgFacialGroomConfig, collider_mesh, 104);
#else
MTG_LAYOUT(MtgFacialGroomConfig, 104, 4);
MTG_OFFSET(MtgFacialGroomConfig, collider_mesh, 100);
#endif

#if !defined(__EMSCRIPTEN__)
MTG_LAYOUT(void*, 8, 8);

MTG_LAYOUT(MtgTextureView, 56, 8);
MTG_OFFSET(MtgTextureView, struct_size, 0);
MTG_OFFSET(MtgTextureView, width, 4);
MTG_OFFSET(MtgTextureView, height, 8);
MTG_OFFSET(MtgTextureView, row_order, 12);
MTG_OFFSET(MtgTextureView, row_stride_bytes, 16);
MTG_OFFSET(MtgTextureView, byte_count, 24);
MTG_OFFSET(MtgTextureView, pixels_rgba, 32);
MTG_OFFSET(MtgTextureView, encoding, 40);
MTG_OFFSET(MtgTextureView, wrap_u, 44);
MTG_OFFSET(MtgTextureView, wrap_v, 48);
MTG_OFFSET(MtgTextureView, reserved, 52);

MTG_LAYOUT(MtgMaterialView, 32, 8);
MTG_OFFSET(MtgMaterialView, base_color, 0);
MTG_OFFSET(MtgMaterialView, normal_gl, 8);
MTG_OFFSET(MtgMaterialView, base_color_linear_rgb, 16);
MTG_OFFSET(MtgMaterialView, reserved, 28);

MTG_LAYOUT(MtgInputMesh, 80, 8);
MTG_OFFSET(MtgInputMesh, struct_size, 0);
MTG_OFFSET(MtgInputMesh, abi_version, 4);
MTG_OFFSET(MtgInputMesh, vertex_count, 8);
MTG_OFFSET(MtgInputMesh, triangle_count, 12);
MTG_OFFSET(MtgInputMesh, positions_xyz, 16);
MTG_OFFSET(MtgInputMesh, triangle_indices, 24);
MTG_OFFSET(MtgInputMesh, triangle_uv, 32);
MTG_OFFSET(MtgInputMesh, normal_triangle_uv, 40);
MTG_OFFSET(MtgInputMesh, colors_rgba, 48);
MTG_OFFSET(MtgInputMesh, materials, 56);
MTG_OFFSET(MtgInputMesh, triangle_material_slot, 64);
MTG_OFFSET(MtgInputMesh, material_count, 72);
MTG_OFFSET(MtgInputMesh, color_domain, 76);

MTG_LAYOUT(MtgCanonicalFrameV1, 64, 8);
MTG_OFFSET(MtgCanonicalFrameV1, origin_world, 0);
MTG_OFFSET(MtgCanonicalFrameV1, world_units_per_canonical_unit, 24);
MTG_OFFSET(MtgCanonicalFrameV1, resolved_front_axis, 32);
MTG_OFFSET(MtgCanonicalFrameV1, head_center, 36);
MTG_OFFSET(MtgCanonicalFrameV1, skull_radius, 48);
MTG_OFFSET(MtgCanonicalFrameV1, crown_center, 52);
MTG_LAYOUT(MtgNeuralFlowPriorV1, 48, 8);
MTG_OFFSET(MtgNeuralFlowPriorV1, struct_size, 0);
MTG_OFFSET(MtgNeuralFlowPriorV1, flags, 4);
MTG_OFFSET(MtgNeuralFlowPriorV1, face_count, 8);
MTG_OFFSET(MtgNeuralFlowPriorV1, flow_min_confidence, 12);
MTG_OFFSET(MtgNeuralFlowPriorV1, cut_threshold, 16);
MTG_OFFSET(MtgNeuralFlowPriorV1, flow_blend_weight, 20);
MTG_OFFSET(MtgNeuralFlowPriorV1, face_dir_canonical_xyz, 24);
MTG_OFFSET(MtgNeuralFlowPriorV1, face_confidence, 32);
MTG_OFFSET(MtgNeuralFlowPriorV1, halfedge_cut_prob, 40);

MTG_LAYOUT(MtgScalpInputV1, 32, 8);
MTG_OFFSET(MtgScalpInputV1, struct_size, 0);
MTG_OFFSET(MtgScalpInputV1, version, 4);
MTG_OFFSET(MtgScalpInputV1, mesh, 8);
MTG_OFFSET(MtgScalpInputV1, face_mask_count, 16);
MTG_OFFSET(MtgScalpInputV1, flags, 20);
MTG_OFFSET(MtgScalpInputV1, face_mask, 24);

MTG_LAYOUT(MtgSolveConfig, 96, 8);
MTG_OFFSET(MtgSolveConfig, struct_size, 0);
MTG_OFFSET(MtgSolveConfig, abi_version, 4);
MTG_OFFSET(MtgSolveConfig, front_axis, 8);
MTG_OFFSET(MtgSolveConfig, parting_mode, 12);
MTG_OFFSET(MtgSolveConfig, seed, 16);
MTG_OFFSET(MtgSolveConfig, strand_count, 20);
MTG_OFFSET(MtgSolveConfig, points_per_curve, 24);
MTG_OFFSET(MtgSolveConfig, max_macro_locks, 28);
MTG_OFFSET(MtgSolveConfig, thread_count, 32);
MTG_OFFSET(MtgSolveConfig, flow_precision, 36);
MTG_OFFSET(MtgSolveConfig, meters_per_world_unit, 40);
MTG_OFFSET(MtgSolveConfig, root_radius_mm, 48);
MTG_OFFSET(MtgSolveConfig, tip_radius_mm, 52);
MTG_OFFSET(MtgSolveConfig, volume_loft, 56);
MTG_OFFSET(MtgSolveConfig, scalp_inset_ratio, 60);
MTG_OFFSET(MtgSolveConfig, head_clearance_mm, 64);
MTG_OFFSET(MtgSolveConfig, depth_step_mm, 68);
MTG_OFFSET(MtgSolveConfig, fallback_color_linear_rgb, 72);
MTG_OFFSET(MtgSolveConfig, reserved, 84);
MTG_OFFSET(MtgSolveConfig, head_mesh, 88);

MTG_LAYOUT(MtgCanonicalFrame, 40, 8);
MTG_OFFSET(MtgCanonicalFrame, origin_world, 0);
MTG_OFFSET(MtgCanonicalFrame, world_units_per_canonical_unit, 24);
MTG_OFFSET(MtgCanonicalFrame, front_axis, 32);
MTG_OFFSET(MtgCanonicalFrame, front_confidence, 36);

MTG_LAYOUT(MtgSolveStats, 128, 8);
MTG_OFFSET(MtgSolveStats, input_vertex_count, 0);
MTG_OFFSET(MtgSolveStats, input_triangle_count, 4);
MTG_OFFSET(MtgSolveStats, active_triangle_count, 8);
MTG_OFFSET(MtgSolveStats, degenerate_triangle_count, 12);
MTG_OFFSET(MtgSolveStats, cavity_triangle_count, 16);
MTG_OFFSET(MtgSolveStats, mannequin_triangle_count, 20);
MTG_OFFSET(MtgSolveStats, neck_plug_triangle_count, 24);
MTG_OFFSET(MtgSolveStats, accessory_triangle_count, 28);
MTG_OFFSET(MtgSolveStats, feature_count, 32);
MTG_OFFSET(MtgSolveStats, macro_lock_count, 36);
MTG_OFFSET(MtgSolveStats, guide_curve_count, 40);
MTG_OFFSET(MtgSolveStats, render_curve_count, 44);
MTG_OFFSET(MtgSolveStats, attached_curve_count, 48);
MTG_OFFSET(MtgSolveStats, posterior_undercoat_curve_count, 52);
MTG_OFFSET(MtgSolveStats, opened_ahoge_count, 56);
MTG_OFFSET(MtgSolveStats, crown_bridge_curve_count, 60);
MTG_OFFSET(MtgSolveStats, elapsed_ms, 64);
MTG_OFFSET(MtgSolveStats, analysis_ms, 72);
MTG_OFFSET(MtgSolveStats, flow_ms, 80);
MTG_OFFSET(MtgSolveStats, trace_emit_ms, 88);
MTG_OFFSET(MtgSolveStats, postpass_ms, 96);
MTG_OFFSET(MtgSolveStats, bake_pack_ms, 104);
MTG_OFFSET(MtgSolveStats, surface_support_p50_mm, 112);
MTG_OFFSET(MtgSolveStats, surface_support_p90_mm, 120);

MTG_LAYOUT(MtgScalpBuffers, 32, 8);
MTG_OFFSET(MtgScalpBuffers, vertex_count, 0);
MTG_OFFSET(MtgScalpBuffers, triangle_count, 4);
MTG_OFFSET(MtgScalpBuffers, positions_xyz, 8);
MTG_OFFSET(MtgScalpBuffers, triangle_indices, 16);
MTG_OFFSET(MtgScalpBuffers, vertex_uv, 24);

MTG_LAYOUT(MtgCurveBuffers, 160, 8);
MTG_OFFSET(MtgCurveBuffers, offsets, 0);
MTG_OFFSET(MtgCurveBuffers, root_uv, 8);
MTG_OFFSET(MtgCurveBuffers, root_triangle, 16);
MTG_OFFSET(MtgCurveBuffers, root_barycentric, 24);
MTG_OFFSET(MtgCurveBuffers, groom_guide, 32);
MTG_OFFSET(MtgCurveBuffers, lock_id, 40);
MTG_OFFSET(MtgCurveBuffers, parent_lock_id, 48);
MTG_OFFSET(MtgCurveBuffers, parent_u, 56);
MTG_OFFSET(MtgCurveBuffers, guide_curve_index, 64);
MTG_OFFSET(MtgCurveBuffers, volume_layer, 72);
MTG_OFFSET(MtgCurveBuffers, volume_depth, 80);
MTG_OFFSET(MtgCurveBuffers, feather_tip, 88);
MTG_OFFSET(MtgCurveBuffers, density_key, 96);
MTG_OFFSET(MtgCurveBuffers, flyaway_key, 104);
MTG_OFFSET(MtgCurveBuffers, source_component, 112);
MTG_OFFSET(MtgCurveBuffers, attachment_component, 120);
MTG_OFFSET(MtgCurveBuffers, foreground_tier, 128);
MTG_OFFSET(MtgCurveBuffers, updo_region, 136);
MTG_OFFSET(MtgCurveBuffers, braid_bundle, 144);
MTG_OFFSET(MtgCurveBuffers, scalp_gather_end, 152);

MTG_LAYOUT(MtgPointBuffers, 144, 8);
MTG_OFFSET(MtgPointBuffers, positions_xyz, 0);
MTG_OFFSET(MtgPointBuffers, radius, 8);
MTG_OFFSET(MtgPointBuffers, source_color_rgba, 16);
MTG_OFFSET(MtgPointBuffers, clump_offset_xyz, 24);
MTG_OFFSET(MtgPointBuffers, finish_allowance, 32);
MTG_OFFSET(MtgPointBuffers, ombre_factor, 40);
MTG_OFFSET(MtgPointBuffers, ribbon_spread_xyz, 48);
MTG_OFFSET(MtgPointBuffers, ribbon_finish, 56);
MTG_OFFSET(MtgPointBuffers, ribbon_normal_xyz, 64);
MTG_OFFSET(MtgPointBuffers, outward_allowance, 72);
MTG_OFFSET(MtgPointBuffers, flyaway_gain, 80);
MTG_OFFSET(MtgPointBuffers, volume_depth, 88);
MTG_OFFSET(MtgPointBuffers, inner_ao, 96);
MTG_OFFSET(MtgPointBuffers, surf_normal_xyz, 104);
MTG_OFFSET(MtgPointBuffers, cav_eligible, 112);
MTG_OFFSET(MtgPointBuffers, cav_3q, 120);
MTG_OFFSET(MtgPointBuffers, parent_point_u, 128);
MTG_OFFSET(MtgPointBuffers, xpbd_bind_u, 136);

MTG_LAYOUT(MtgOutputGroom, 544, 8);
MTG_OFFSET(MtgOutputGroom, struct_size, 0);
MTG_OFFSET(MtgOutputGroom, abi_version, 4);
MTG_OFFSET(MtgOutputGroom, curve_count, 8);
MTG_OFFSET(MtgOutputGroom, point_count, 12);
MTG_OFFSET(MtgOutputGroom, owner, 16);
MTG_OFFSET(MtgOutputGroom, curves, 24);
MTG_OFFSET(MtgOutputGroom, points, 184);
MTG_OFFSET(MtgOutputGroom, scalp, 328);
MTG_OFFSET(MtgOutputGroom, frame, 360);
MTG_OFFSET(MtgOutputGroom, stats, 400);
MTG_OFFSET(MtgOutputGroom, stats_json, 528);
MTG_OFFSET(MtgOutputGroom, stats_json_byte_count, 536);
MTG_OFFSET(MtgOutputGroom, reserved, 540);
#endif /* !defined(__EMSCRIPTEN__) */

#undef MTG_OFFSET
#undef MTG_LAYOUT
#undef MTG_ALIGNOF
#undef MTG_STATIC_ASSERT
#undef MTG_NOEXCEPT

#endif /* MESH_TO_GROOM_C_API_H */
