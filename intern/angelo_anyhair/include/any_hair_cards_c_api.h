#ifndef ANY_HAIR_CARDS_C_API_H
#define ANY_HAIR_CARDS_C_API_H

#include "mesh_to_groom_c_api.h"

#define AH_CARDS_ABI_VERSION 1u
#define AH_CARD_TILE_COUNT_V1 6u
#define AH_CARD_DEFAULT_TRIANGLE_BUDGET 15000u
#define AH_CARD_DEFAULT_ATLAS_SIZE 1024u

#ifdef __cplusplus
#  define AH_CARD_NOEXCEPT noexcept
extern "C" {
#else
#  define AH_CARD_NOEXCEPT
#endif

enum {
    AH_CARD_ARCH = 1u << 0,
    AH_CARD_VFOLD = 1u << 1,
    AH_CARD_FLAT = 1u << 2,
    AH_CARD_SKIP_BUILTIN_ATLAS = 1u << 3,
    AH_CARD_INCLUDE_UNDERCOAT_CAP = 1u << 4, /* permits footprint-trimmed scalp lining and V048 undercoat strips */
};
enum {
    AH_CARD_LAYER_BASE = 0, AH_CARD_LAYER_BODY = 1, AH_CARD_LAYER_BREAKUP = 2,
    AH_CARD_LAYER_LINING = 3, /* recessed scalp strips, dense base tiles 0-1 */
};
enum {
    AH_CARD_RANGE_UNDERCOAT = 1u << 0,
    AH_CARD_RANGE_FRINGE = 1u << 1,
    AH_CARD_RANGE_CHEEK = 1u << 2,
    AH_CARD_RANGE_STRUCTURAL = 1u << 3,
    AH_CARD_RANGE_PLUME_SECTION = 1u << 4,
    AH_CARD_RANGE_DEPTH_UNOBSERVED = 1u << 5, /* at least one station lacks a measured back wall */
    AH_CARD_RANGE_SUPPORT_TRIMMED = 1u << 6,
};
enum {
    AH_CARDS_OUTPUT_PARTIAL_LAYERS = 1u << 0,
    AH_CARDS_OUTPUT_REDUCED_DENSITY = 1u << 1, /* safe triangles < 80% of requested budget */
};
enum {
    AH_CARD_RGBA8_BASE_ALPHA_SRGB = 1, /* straight alpha, neutral strand modulation in RGB */
    AH_CARD_RGBA8_TANGENT_NORMAL_LINEAR = 2, /* +U/+V/+N, encode 0.5 * normal + 0.5, A=255 */
    AH_CARD_RGBA8_DATA_ID_ROOT_DEPTH_AO_LINEAR = 3, /* front strand ID, local V, depth, AO */
    AH_CARD_FORMAT_RGBA8 = 1,
};

#pragma pack(push, 8)
typedef struct AhCardConfigV1 {
    uint32_t struct_size;
    uint32_t abi_version;
    uint32_t seed;               /* zero is a valid seed */
    uint32_t triangle_budget;    /* 0 = 15000, otherwise 5000..35000, hard upper bound */
    uint32_t atlas_width;        /* 0 = 1024. Power of two in [256, 4096]. */
    uint32_t atlas_height;       /* same as width, independent of aspect ratio */
    uint32_t flags;              /* at most one profile bit. No profile bit selects ARCH. */
    uint32_t reserved;           /* zero */
} AhCardConfigV1;

typedef struct AhCardVertexV1 {
    float position[3];           /* world BU, same frame as the input */
    float normal[3];             /* unit world normal */
    float tangent[4];            /* unit +U, orthogonal to normal. B = w * cross(N, T). */
    float uv[2];                 /* +V up, root to tip by visible arc length */
    float linear_rgba[4];        /* source tint in scene-linear RGB, A=1 */
} AhCardVertexV1;

typedef struct AhCardRangeV1 {
    uint32_t first_vertex;
    uint32_t vertex_count;
    uint32_t first_index;        /* index element offset, not triangle offset */
    uint32_t index_count;
    uint32_t guide_curve_index;  /* final ABI 101 guide prefix for the same mesh and solve config */
    uint32_t tile_id;
    uint32_t layer;
    uint32_t flags;
} AhCardRangeV1;

typedef struct AhCardAtlasPlaneV1 {
    uint32_t semantic;
    uint32_t format;
    uint32_t width;
    uint32_t height;
    uint32_t byte_stride;
    uint32_t row_order;          /* MTG_ROW_V0_FIRST */
    uint64_t byte_count;
    const uint8_t* pixels;
} AhCardAtlasPlaneV1;

typedef struct AhOutputCardsV1 {
    uint32_t struct_size;
    uint32_t abi_version;
    uint32_t vertex_count;
    uint32_t index_count;
    uint32_t card_count;
    uint32_t atlas_plane_count;
    uint32_t tile_count;
    uint32_t flags;
    void* owner;
    const AhCardVertexV1* vertices;
    const uint32_t* indices;     /* global vertex indices, world front-face winding */
    const AhCardRangeV1* cards;
    const AhCardAtlasPlaneV1* atlas_planes;
    MtgCanonicalFrame frame;
    double meters_per_world_unit;
    double groom_mm_world;
} AhOutputCardsV1;
#pragma pack(pop)

/* Six strip rectangles partition U. Tile i spans texel columns
 * [i*width/6,(i+1)*width/6), with integer division. Keep a gutter of
 * max(4, width/128) columns and max(4, height/128) rows on either side.
 * UV endpoints reference the centers of the first and last interior texels.
 * SKIP_BUILTIN_ATLAS uses the same UV layout and publishes zero planes.
 * Stations are stored root first, from minimum to maximum U within each row.
 * ARCH/VFOLD/FLAT have respectively 4/3/2 vertices per station. */

/* Initialize *out_cards to zero and set size/version. NULL configs select
 * defaults. On failure an empty output stays empty and a live output stays
 * valid. The originating DLL owns the immutable views until free. Do not
 * copy owning structs, free individual views, or race operations on an output.
 * Returns an MTG_* status. The caller retains input allocations until return. */
MTG_API uint32_t MTG_CALL ah_cards_abi_version(void) AH_CARD_NOEXCEPT;
/* Borrowed thread-local ASCII diagnostic, reset on the next cards solve. */
MTG_API const char* MTG_CALL ah_cards_last_error(void) AH_CARD_NOEXCEPT;
MTG_API int32_t MTG_CALL ah_solve_cards_v1(const MtgInputMesh* source, const MtgSolveConfig* solve_config,
                                         const AhCardConfigV1* card_config, AhOutputCardsV1* out_cards) AH_CARD_NOEXCEPT;
MTG_API void MTG_CALL ah_free_cards_v1(AhOutputCardsV1* out_cards) AH_CARD_NOEXCEPT;

/* Cards v2 uses the target-native ABI. WASM JavaScript uses flat exports, not these layouts. */
#define AH_CARDS_ABI_VERSION_2 2u
#define AH_CARDS_V2_MAX_TILES 32u
#define AH_CARDS_V2_MIN_TRIANGLES 5000u
#define AH_CARDS_V2_MAX_TRIANGLES 80000u
#define AH_CARDS_V2_ANIME_TRIANGLES 16000u
#define AH_CARDS_V2_REALISTIC_TRIANGLES 32000u
#define AH_CARDS_V2_DEFAULT_ATLAS_SIZE 1024u

enum {
    /* Opaque gradient emits layered closed blades. Alpha atlas uses fitted ribbons. */
    AH_CARD_STYLE_ANIME_VROID_TUBE = 1,
    AH_CARD_STYLE_REALISTIC_MH_STRIP = 2,
};
enum {
    AH_CARD_MATERIAL_OPAQUE_GRADIENT = 1,
    AH_CARD_MATERIAL_ALPHA_ATLAS = 2,
};
enum {
    AH_CARD_V2_SKIP_ATLAS = AH_CARD_SKIP_BUILTIN_ATLAS,
    AH_CARD_V2_BAKE_ALBEDO_ALPHA = 1u << 0,
    AH_CARD_V2_BAKE_NORMAL_FLOW = 1u << 1,
    AH_CARD_V2_BAKE_ATTR_ID_DEPTH = 1u << 2,
    AH_CARD_V2_BAKE_ALL = (1u << 3) - 1u,
};
enum {
    AH_CARD_V2_ALBEDO_ALPHA_SRGB = 0x201, /* sRGB RGB modulation for linear vertex tint, straight A */
    AH_CARD_V2_NORMAL_FLOW_LINEAR = 0x202, /* RGB = tangent normal mapped to [0,1], A = flow angle in turns from +U */
    AH_CARD_V2_ATTR_ID_DEPTH_LINEAR = 0x203, /* R = tile-local fiber ID, G = local V, B = normalized depth, A = occupancy */
};
enum {
    AH_CARD_V2_DENSITY_LIGHT = 0, AH_CARD_V2_DENSITY_MEDIUM = 1, AH_CARD_V2_DENSITY_DENSE = 2,
    AH_CARD_V2_TILE_BASE = 1u << AH_CARD_LAYER_BASE,
    AH_CARD_V2_TILE_BODY = 1u << AH_CARD_LAYER_BODY,
    AH_CARD_V2_TILE_BREAKUP = 1u << AH_CARD_LAYER_BREAKUP,
    AH_CARD_V2_TILE_LINING = 1u << AH_CARD_LAYER_LINING,
};
enum {
    AH_CARD_V2_FEATURE_SHEET = 0,
    AH_CARD_V2_FEATURE_BANG = 1,
    AH_CARD_V2_FEATURE_CHEEK = 2,
    AH_CARD_V2_FEATURE_CURL = 3,
    AH_CARD_V2_FEATURE_DRILL = 4,
    AH_CARD_V2_FEATURE_BRAID = 5,
    AH_CARD_V2_FEATURE_WISP = 6,
    AH_CARD_V2_FEATURE_RAISED = 7,
    AH_CARD_V2_FEATURE_POSTERIOR = 8,
    AH_CARD_V2_FEATURE_UPDO = 9,
};
enum {
    AH_CARD_V2_TIP_UNOBSERVED = 0,
    AH_CARD_V2_TIP_TAPERED = 1,
    AH_CARD_V2_TIP_BLUNT = 2,
    AH_CARD_V2_TIP_MULTI = 3,
};
enum {
    AH_CARD_V2_RANGE_DEPTH_UNOBSERVED = 1u << 0, /* at least one station has no paired depth witness */
    AH_CARD_V2_RANGE_WIDTH_UNOBSERVED = 1u << 1, /* at least one station uses a designed width */
    AH_CARD_V2_RANGE_RAISED_SECTION = 1u << 2,   /* at least one station uses a directly measured raised cut */
    AH_CARD_V2_RANGE_LOFT_CAPS = 1u << 3, /* quad body first, then triangle-only caps */
    AH_CARD_V2_RANGE_SCULPTED_APEX = 1u << 4, /* terminal row is anchored to a detected source apex */
    AH_CARD_V2_OUTPUT_REDUCED_DENSITY = 1u << 0, /* emitted triangles < 80% of effective budget */
    AH_CARD_V2_OUTPUT_REJECTED_RAILS = 1u << 1, /* collapsed card geometry was omitted */
};

#pragma pack(push, 8)
typedef struct AhCardsV2Config {
    uint32_t struct_size;
    uint32_t abi_version;
    uint32_t style_mode;       /* zero selects Anime */
    uint32_t material_mode;    /* zero selects opaque for Anime, alpha for Realistic */
    uint32_t seed;             /* geometry/material seed, independent of the structural solve seed. Zero is valid. */
    uint32_t triangle_budget;  /* zero = style default, otherwise [5000, 80000], hard upper bound */
    uint32_t atlas_width;      /* zero = backend default, otherwise a power of two in [256,4096] */
    uint32_t atlas_height;     /* same as width, independently */
    uint32_t tile_count;       /* zero = style default, otherwise [1,32] */
    uint32_t atlas_plane_mask; /* zero = all three planes. AH_CARD_V2_SKIP_ATLAS overrides this mask. */
    uint32_t flags;            /* AH_CARD_V2_SKIP_ATLAS or zero */
    uint32_t reserved;         /* zero */
    const MtgScalpInputV1* scalp; /* optional borrowed authored scalp, descriptor version 1 */
} AhCardsV2Config;

typedef struct AhCardsV2TileRect {
    float u0, v0, u1, v1; /* normalized centers of the first and last interior texels, V=0 at bottom */
    uint32_t density_class;
    uint32_t role_flags;
} AhCardsV2TileRect;

typedef struct AhCardsV2Vertex {
    float position[3];     /* world units, same frame as input */
    float normal[3];       /* unit world normal */
    float linear_rgba[4];  /* source tint in scene-linear RGB, A=1 */
} AhCardsV2Vertex;

typedef struct AhCardsV2CardRange {
    uint32_t first_vertex;
    uint32_t vertex_count;
    uint32_t first_index;      /* offsets and counts are in index elements */
    uint32_t index_count;
    uint32_t first_quad_index;
    uint32_t quad_index_count; /* quads replace the triangle prefix, or all triangles unless LOFT_CAPS is set */
    uint32_t structural_lock_id; /* Realistic: Stage 2 representative ID. Anime: dense synthesized lock ID. */
    int32_t component_id;      /* welded exterior component domain, MTG_INVALID_ID when absent */
    uint32_t feature_role;     /* AH_CARD_V2_FEATURE_* */
    uint32_t layer_role;       /* AH_CARD_LAYER_* */
    uint32_t tip_archetype;    /* AH_CARD_V2_TIP_* */
    uint32_t tile_index;       /* index in tiles[] */
    uint32_t is_closed_tube;   /* 0 or 1. A 1 denotes a closed, indexed surface including both end caps. */
    uint32_t flags;            /* AH_CARD_V2_RANGE_* */
} AhCardsV2CardRange;

typedef struct AhCardsV2AtlasPlane {
    uint32_t semantic;        /* AH_CARD_V2_*_LINEAR or AH_CARD_V2_ALBEDO_ALPHA_SRGB */
    uint32_t format;          /* AH_CARD_FORMAT_RGBA8 */
    uint32_t width;
    uint32_t height;
    uint32_t byte_stride;     /* width * 4 */
    uint32_t row_order;       /* MTG_ROW_V0_FIRST */
    uint64_t byte_count;
    const uint8_t* pixels;
} AhCardsV2AtlasPlane;

typedef struct AhCardsV2Output {
    uint32_t struct_size;
    uint32_t abi_version;
    uint32_t vertex_count;
    uint32_t index_count;
    uint32_t quad_index_count;
    uint32_t card_count;
    uint32_t tile_count;
    uint32_t atlas_plane_count;
    uint32_t structural_lock_count; /* includes locks not selected by the backend */
    uint32_t triangle_budget;       /* effective upper bound, index_count / 3 <= this value */
    uint32_t style_mode;
    uint32_t material_mode;
    uint32_t flags;                 /* AH_CARD_V2_OUTPUT_* */
    uint32_t reserved;              /* zero */
    void* owner;
    const AhCardsV2Vertex* vertices;
    const uint32_t* indices;        /* global, world front-face CCW, triples */
    const uint32_t* quad_indices;   /* global, world front-face CCW, groups of four */
    const float* index_uv;          /* 2 * index_count floats, UV per face corner */
    const float* quad_index_uv;     /* 2 * quad_index_count floats, UV per face corner */
    const AhCardsV2CardRange* cards;
    const AhCardsV2TileRect* tiles;
    const AhCardsV2AtlasPlane* atlas_planes; /* null when skipped */
    MtgCanonicalFrame frame;
    double meters_per_world_unit;
    double groom_mm_world;
    double stage02_ms;             /* structural analysis and geodesic field, plus tracing and locks for Realistic */
    double backend_ms;             /* topology and UV generation */
    double atlas_ms;               /* pixel bake, exactly zero in skip mode */
} AhCardsV2Output;
/* Optional immutable sidecar. IDs are dense in their respective arrays.
 * MTG_INVALID_ID denotes an absent throat or braid section. Positions and
 * distances use the same world BU as card vertices. T x N = B. */
#define AH_CARDS_MOTION_VERSION 1u
enum { AH_CARD_MOTION_LOOSE = 0, AH_CARD_MOTION_TAIL = 1, AH_CARD_MOTION_BRAID = 2 };

typedef struct AhCardsMotionGuide {
    uint32_t first_point, point_count, structural_lock_id, motion_group_id;
    int32_t component_id, attachment_component_id, scalp_triangle, throat_index;
    uint32_t feature_role, group_kind, emergence_index; /* local index, pin is point 0 */
    float scalp_barycentric[3];
} AhCardsMotionGuide;

typedef struct AhCardsMotionPoint {
    float position[3], tangent[3], normal[3], binormal[3];
    float scalp_arc_u; /* full pin-to-tip arc, independent of atlas V */
    int32_t braid_section;
} AhCardsMotionPoint;

typedef struct AhCardsMotionRow {
    uint32_t first_vertex, vertex_count, card_id, guide_id;
    uint32_t motion_group_id, layer_id, segment; /* guide-local segment */
    float fraction, scalp_arc_u, rest_width, rest_thickness;
} AhCardsMotionRow;

typedef struct AhCardsMotionRig {
    uint32_t struct_size, version, guide_count, point_count, row_count, group_count;
    const AhCardsMotionGuide* guides;
    const AhCardsMotionPoint* points;
    const AhCardsMotionRow* rows;
    float head_center[3], head_radii[3]; /* world XYZ axes */
    float neck_center_xy[2], neck_top_radii_xy[2], neck_bottom_radii_xy[2];
    float neck_z_bottom, neck_z_top; /* absent if top <= bottom */
    float skull_radius;
    uint32_t reserved;
} AhCardsMotionRig;
#pragma pack(pop)

/* Enable MTG_BUILD_CARDS_V2 for the v2 exports. The legacy version
 * query still returns 1. Both solves report diagnostics via ah_cards_last_error.
 *
 * Initialize out_cards to zero except for size and ABI version. A non-OK
 * return leaves it intact. NULL configs select defaults. The solve borrows
 * every input descriptor and its backing buffers only until it returns.
 * solve_config uses ABI 101. strand_count, points_per_curve and max_macro_locks
 * are ignored by v2. The input and the destination must not alias.
 *
 * Keep one owning output struct and the library loaded until ah_free_cards_v2.
 * Never copy the owner, free individual views, or race solve/free or view reads
 * on an output. Free is idempotent on a valid descriptor and restores the
 * initialized empty state. Empty views have null pointers. Skip mode preserves
 * tiles and the full corner UV streams. Longitudinal UVs use +V root to tip.
 * Corner UVs allow a seam on a welded tube and independent cap UVs. */
MTG_API uint32_t MTG_CALL ah_cards_abi_version_v2(void) AH_CARD_NOEXCEPT;
MTG_API int32_t MTG_CALL ah_solve_cards_v2(const MtgInputMesh* source, const MtgSolveConfig* solve_config,
                                         const AhCardsV2Config* card_config, AhCardsV2Output* out_cards) AH_CARD_NOEXCEPT;
MTG_API void MTG_CALL ah_free_cards_v2(AhCardsV2Output* out_cards) AH_CARD_NOEXCEPT;
/* Borrow the motion sidecar until the owning output is freed. Initialize
 * the destination with its size/version. A
 * failed query leaves the destination untouched. */
MTG_API int32_t MTG_CALL ah_cards_motion_rig_v2(const AhCardsV2Output* cards,
                                               AhCardsMotionRig* rig) AH_CARD_NOEXCEPT;


#ifdef __cplusplus
}
#  define AH_CARD_ASSERT(cond, text) static_assert(cond, text)
#  define AH_CARD_ALIGNOF(type) alignof(type)
#else
#  define AH_CARD_ASSERT(cond, text) _Static_assert(cond, text)
#  define AH_CARD_ALIGNOF(type) _Alignof(type)
#endif

#define AH_CARD_LAYOUT(type, size, align) \
    AH_CARD_ASSERT(sizeof(type) == size && AH_CARD_ALIGNOF(type) == align, "ABI v1 layout: " #type)
#define AH_CARD_OFFSET(type, field, bytes) \
    AH_CARD_ASSERT(offsetof(type, field) == bytes, "ABI v1 offset: " #type "." #field)

AH_CARD_LAYOUT(AhCardConfigV1, 32, 4);
AH_CARD_OFFSET(AhCardConfigV1, struct_size, 0);
AH_CARD_OFFSET(AhCardConfigV1, abi_version, 4);
AH_CARD_OFFSET(AhCardConfigV1, seed, 8);
AH_CARD_OFFSET(AhCardConfigV1, triangle_budget, 12);
AH_CARD_OFFSET(AhCardConfigV1, atlas_width, 16);
AH_CARD_OFFSET(AhCardConfigV1, atlas_height, 20);
AH_CARD_OFFSET(AhCardConfigV1, flags, 24);
AH_CARD_OFFSET(AhCardConfigV1, reserved, 28);
AH_CARD_LAYOUT(AhCardVertexV1, 64, 4);
AH_CARD_OFFSET(AhCardVertexV1, position, 0);
AH_CARD_OFFSET(AhCardVertexV1, normal, 12);
AH_CARD_OFFSET(AhCardVertexV1, tangent, 24);
AH_CARD_OFFSET(AhCardVertexV1, uv, 40);
AH_CARD_OFFSET(AhCardVertexV1, linear_rgba, 48);
AH_CARD_LAYOUT(AhCardRangeV1, 32, 4);
AH_CARD_OFFSET(AhCardRangeV1, first_vertex, 0);
AH_CARD_OFFSET(AhCardRangeV1, vertex_count, 4);
AH_CARD_OFFSET(AhCardRangeV1, first_index, 8);
AH_CARD_OFFSET(AhCardRangeV1, index_count, 12);
AH_CARD_OFFSET(AhCardRangeV1, guide_curve_index, 16);
AH_CARD_OFFSET(AhCardRangeV1, tile_id, 20);
AH_CARD_OFFSET(AhCardRangeV1, layer, 24);
AH_CARD_OFFSET(AhCardRangeV1, flags, 28);
AH_CARD_LAYOUT(AhCardAtlasPlaneV1, 40, 8);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, semantic, 0);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, format, 4);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, width, 8);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, height, 12);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, byte_stride, 16);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, row_order, 20);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, byte_count, 24);
AH_CARD_OFFSET(AhCardAtlasPlaneV1, pixels, 32);
AH_CARD_LAYOUT(AhOutputCardsV1, (sizeof(void*) == 8 ? 128 : 112), 8);
AH_CARD_OFFSET(AhOutputCardsV1, struct_size, 0);
AH_CARD_OFFSET(AhOutputCardsV1, abi_version, 4);
AH_CARD_OFFSET(AhOutputCardsV1, vertex_count, 8);
AH_CARD_OFFSET(AhOutputCardsV1, index_count, 12);
AH_CARD_OFFSET(AhOutputCardsV1, card_count, 16);
AH_CARD_OFFSET(AhOutputCardsV1, atlas_plane_count, 20);
AH_CARD_OFFSET(AhOutputCardsV1, tile_count, 24);
AH_CARD_OFFSET(AhOutputCardsV1, flags, 28);
AH_CARD_OFFSET(AhOutputCardsV1, owner, 32);
AH_CARD_OFFSET(AhOutputCardsV1, vertices, (sizeof(void*) == 8 ? 40 : 36));
AH_CARD_OFFSET(AhOutputCardsV1, indices, (sizeof(void*) == 8 ? 48 : 40));
AH_CARD_OFFSET(AhOutputCardsV1, cards, (sizeof(void*) == 8 ? 56 : 44));
AH_CARD_OFFSET(AhOutputCardsV1, atlas_planes, (sizeof(void*) == 8 ? 64 : 48));
AH_CARD_OFFSET(AhOutputCardsV1, frame, (sizeof(void*) == 8 ? 72 : 56));
AH_CARD_OFFSET(AhOutputCardsV1, meters_per_world_unit, (sizeof(void*) == 8 ? 112 : 96));
AH_CARD_OFFSET(AhOutputCardsV1, groom_mm_world, (sizeof(void*) == 8 ? 120 : 104));
#define AH_CARDS_V2_LAYOUT(type, size, align) \
    AH_CARD_ASSERT(sizeof(type) == size && AH_CARD_ALIGNOF(type) == align, "ABI v2 layout: " #type)
#define AH_CARDS_V2_OFFSET(type, field, bytes) \
    AH_CARD_ASSERT(offsetof(type, field) == bytes, "ABI v2 offset: " #type "." #field)

AH_CARDS_V2_LAYOUT(AhCardsV2Config, (sizeof(void*) == 8 ? 56 : 52), sizeof(void*));
AH_CARDS_V2_OFFSET(AhCardsV2Config, struct_size, 0);
AH_CARDS_V2_OFFSET(AhCardsV2Config, abi_version, 4);
AH_CARDS_V2_OFFSET(AhCardsV2Config, style_mode, 8);
AH_CARDS_V2_OFFSET(AhCardsV2Config, material_mode, 12);
AH_CARDS_V2_OFFSET(AhCardsV2Config, seed, 16);
AH_CARDS_V2_OFFSET(AhCardsV2Config, triangle_budget, 20);
AH_CARDS_V2_OFFSET(AhCardsV2Config, atlas_width, 24);
AH_CARDS_V2_OFFSET(AhCardsV2Config, atlas_height, 28);
AH_CARDS_V2_OFFSET(AhCardsV2Config, tile_count, 32);
AH_CARDS_V2_OFFSET(AhCardsV2Config, atlas_plane_mask, 36);
AH_CARDS_V2_OFFSET(AhCardsV2Config, flags, 40);
AH_CARDS_V2_OFFSET(AhCardsV2Config, reserved, 44);
AH_CARDS_V2_OFFSET(AhCardsV2Config, scalp, 48);

AH_CARDS_V2_LAYOUT(AhCardsV2TileRect, 24, 4);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, u0, 0);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, v0, 4);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, u1, 8);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, v1, 12);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, density_class, 16);
AH_CARDS_V2_OFFSET(AhCardsV2TileRect, role_flags, 20);

AH_CARDS_V2_LAYOUT(AhCardsV2Vertex, 40, 4);
AH_CARDS_V2_OFFSET(AhCardsV2Vertex, position, 0);
AH_CARDS_V2_OFFSET(AhCardsV2Vertex, normal, 12);
AH_CARDS_V2_OFFSET(AhCardsV2Vertex, linear_rgba, 24);

AH_CARDS_V2_LAYOUT(AhCardsV2CardRange, 56, 4);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, first_vertex, 0);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, vertex_count, 4);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, first_index, 8);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, index_count, 12);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, first_quad_index, 16);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, quad_index_count, 20);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, structural_lock_id, 24);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, component_id, 28);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, feature_role, 32);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, layer_role, 36);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, tip_archetype, 40);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, tile_index, 44);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, is_closed_tube, 48);
AH_CARDS_V2_OFFSET(AhCardsV2CardRange, flags, 52);

AH_CARDS_V2_LAYOUT(AhCardsV2AtlasPlane, 40, 8);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, semantic, 0);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, format, 4);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, width, 8);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, height, 12);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, byte_stride, 16);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, row_order, 20);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, byte_count, 24);
AH_CARDS_V2_OFFSET(AhCardsV2AtlasPlane, pixels, 32);

AH_CARDS_V2_LAYOUT(AhCardsV2Output, (sizeof(void*) == 8 ? 208 : 176), 8);
AH_CARDS_V2_OFFSET(AhCardsV2Output, struct_size, 0);
AH_CARDS_V2_OFFSET(AhCardsV2Output, abi_version, 4);
AH_CARDS_V2_OFFSET(AhCardsV2Output, vertex_count, 8);
AH_CARDS_V2_OFFSET(AhCardsV2Output, index_count, 12);
AH_CARDS_V2_OFFSET(AhCardsV2Output, quad_index_count, 16);
AH_CARDS_V2_OFFSET(AhCardsV2Output, card_count, 20);
AH_CARDS_V2_OFFSET(AhCardsV2Output, tile_count, 24);
AH_CARDS_V2_OFFSET(AhCardsV2Output, atlas_plane_count, 28);
AH_CARDS_V2_OFFSET(AhCardsV2Output, structural_lock_count, 32);
AH_CARDS_V2_OFFSET(AhCardsV2Output, triangle_budget, 36);
AH_CARDS_V2_OFFSET(AhCardsV2Output, style_mode, 40);
AH_CARDS_V2_OFFSET(AhCardsV2Output, material_mode, 44);
AH_CARDS_V2_OFFSET(AhCardsV2Output, flags, 48);
AH_CARDS_V2_OFFSET(AhCardsV2Output, reserved, 52);
AH_CARDS_V2_OFFSET(AhCardsV2Output, owner, 56);
AH_CARDS_V2_OFFSET(AhCardsV2Output, vertices, (sizeof(void*) == 8 ? 64 : 60));
AH_CARDS_V2_OFFSET(AhCardsV2Output, indices, (sizeof(void*) == 8 ? 72 : 64));
AH_CARDS_V2_OFFSET(AhCardsV2Output, quad_indices, (sizeof(void*) == 8 ? 80 : 68));
AH_CARDS_V2_OFFSET(AhCardsV2Output, index_uv, (sizeof(void*) == 8 ? 88 : 72));
AH_CARDS_V2_OFFSET(AhCardsV2Output, quad_index_uv, (sizeof(void*) == 8 ? 96 : 76));
AH_CARDS_V2_OFFSET(AhCardsV2Output, cards, (sizeof(void*) == 8 ? 104 : 80));
AH_CARDS_V2_OFFSET(AhCardsV2Output, tiles, (sizeof(void*) == 8 ? 112 : 84));
AH_CARDS_V2_OFFSET(AhCardsV2Output, atlas_planes, (sizeof(void*) == 8 ? 120 : 88));
AH_CARDS_V2_OFFSET(AhCardsV2Output, frame, (sizeof(void*) == 8 ? 128 : 96));
AH_CARDS_V2_OFFSET(AhCardsV2Output, meters_per_world_unit, (sizeof(void*) == 8 ? 168 : 136));
AH_CARDS_V2_OFFSET(AhCardsV2Output, groom_mm_world, (sizeof(void*) == 8 ? 176 : 144));
AH_CARDS_V2_OFFSET(AhCardsV2Output, stage02_ms, (sizeof(void*) == 8 ? 184 : 152));
AH_CARDS_V2_OFFSET(AhCardsV2Output, backend_ms, (sizeof(void*) == 8 ? 192 : 160));
AH_CARDS_V2_OFFSET(AhCardsV2Output, atlas_ms, (sizeof(void*) == 8 ? 200 : 168));
AH_CARDS_V2_LAYOUT(AhCardsMotionGuide, 56, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, first_point, 0);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, point_count, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, structural_lock_id, 8);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, motion_group_id, 12);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, component_id, 16);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, attachment_component_id, 20);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, scalp_triangle, 24);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, throat_index, 28);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, feature_role, 32);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, group_kind, 36);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, emergence_index, 40);
AH_CARDS_V2_OFFSET(AhCardsMotionGuide, scalp_barycentric, 44);
AH_CARDS_V2_LAYOUT(AhCardsMotionPoint, 56, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, position, 0);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, tangent, 12);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, normal, 24);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, binormal, 36);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, scalp_arc_u, 48);
AH_CARDS_V2_OFFSET(AhCardsMotionPoint, braid_section, 52);
AH_CARDS_V2_LAYOUT(AhCardsMotionRow, 44, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, first_vertex, 0);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, vertex_count, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, card_id, 8);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, guide_id, 12);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, motion_group_id, 16);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, layer_id, 20);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, segment, 24);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, fraction, 28);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, scalp_arc_u, 32);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, rest_width, 36);
AH_CARDS_V2_OFFSET(AhCardsMotionRow, rest_thickness, 40);
AH_CARDS_V2_LAYOUT(AhCardsMotionRig, (sizeof(void*) == 8 ? 112 : 100), sizeof(void*));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, struct_size, 0);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, version, 4);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, guide_count, 8);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, point_count, 12);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, row_count, 16);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, group_count, 20);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, guides, 24);
AH_CARDS_V2_OFFSET(AhCardsMotionRig, points, (sizeof(void*) == 8 ? 32 : 28));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, rows, (sizeof(void*) == 8 ? 40 : 32));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, head_center, (sizeof(void*) == 8 ? 48 : 36));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, head_radii, (sizeof(void*) == 8 ? 60 : 48));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, neck_center_xy, (sizeof(void*) == 8 ? 72 : 60));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, neck_top_radii_xy, (sizeof(void*) == 8 ? 80 : 68));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, neck_bottom_radii_xy, (sizeof(void*) == 8 ? 88 : 76));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, neck_z_bottom, (sizeof(void*) == 8 ? 96 : 84));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, neck_z_top, (sizeof(void*) == 8 ? 100 : 88));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, skull_radius, (sizeof(void*) == 8 ? 104 : 92));
AH_CARDS_V2_OFFSET(AhCardsMotionRig, reserved, (sizeof(void*) == 8 ? 108 : 96));
#undef AH_CARDS_V2_LAYOUT
#undef AH_CARDS_V2_OFFSET

#undef AH_CARD_NOEXCEPT
#undef AH_CARD_LAYOUT
#undef AH_CARD_OFFSET
#undef AH_CARD_ASSERT
#undef AH_CARD_ALIGNOF

#endif

