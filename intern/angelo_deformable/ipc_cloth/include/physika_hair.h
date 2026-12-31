/* SPDX-License-Identifier: MIT OR Apache-2.0
 * Physika's hair and fur for any program. SI units: metres, seconds, kilograms, newtons. In the same library as physika_cloth.h.
 *
 *   hair_solver *s = hair_new(&scene, &options);
 *   for (each frame) { hair_step(s, &motion, &report); hair_read(s, x, NULL); }
 *   hair_free(s);
 *
 * Every array belongs to the caller and is copied, none is kept. A solver may be used from any thread, by one at a time.
 * Set `size` of a struct to its sizeof and the rest to zero: what is zero or NULL then has the meaning given. */
#ifndef PHYSIKA_HAIR_H
#define PHYSIKA_HAIR_H
#include "physika_cloth.h"
#ifdef __cplusplus
extern "C" {
#endif

/* One real fibre and how it grows. */
typedef struct hair_fibre {
  double diameter;             /* m */
  double young;                /* Pa. 0: 4e9, keratin */
  double density;              /* kg/m3. 0: 1300 */
  double twist;                /* stiffness against twisting over that against bending. 0: .71 */
  double damping;              /* s, viscosity over stiffness */
  double friction, grip;       /* hair on hair, hair on bodies */
  double cling;                /* m/s2: how much a groom holds together besides by pressure, times friction */
  double air;                  /* drag of the air, times that of a smooth thin fibre. 1 is air */
} hair_fibre;

typedef struct hair_scene {
  size_t size;
  int hairs, points, body_points, body_triangles;
  const int *first;            /* hairs + 1: where each hair begins in `point`, root first, two points at least */
  const double *point;         /* 3 a point: the groom as drawn, at the start */
  hair_fibre fibre;
  const double *thick;         /* a point: times the diameter. NULL: 1 */
  const double *stands_for;    /* a hair: how many real ones. NULL: 1 */
  double hold;                 /* 1: the drawn groom is what is seen with its weight on. 0: without weight, it sinks */
  double gravity[3];           /* m/s2, the weight that `hold` means */
  const double *stay;          /* a point, 1/s2: a spring to its drawn place on the skin, N a kg and m. NULL: 0 */
  const double *body;          /* 3 a point, at the start. Closed pieces, or with normals to the side where hair is */
  const int *body_triangle;    /* 3 each */
  double gap;                  /* m, kept from bodies. Hair drawn closer stays as close. 0: .001 */
} hair_scene;

typedef struct hair_options {
  size_t size;
  const char *device;          /* as in cloth_options */
  int threads;
  int steps;                   /* a call at least, 0: 384 a second */
  double tolerance;            /* m: a step is solved when nothing moves further in a round. 0: a hundredth of `gap` */
  int (*go_on)(void *user);
  void *user;
} hair_options;

/* What happens until the next time, usually a frame. */
typedef struct hair_motion {
  size_t size;
  double seconds;
  const double *root;          /* 3 a hair: where it grows then. NULL: stays */
  const double *turn;          /* 4 a hair, x y z w: how its skin has turned since the start. NULL: as before */
  const double *body;          /* 3 a body point. NULL: stay */
  double gravity[3];
  double wind[3];              /* m/s */
  const double *pull;          /* m/s2, 3 a point, on top of gravity: any other field. NULL: none */
  const double *breeze;        /* m/s, 3 a point, on top of wind: air that doesn't move alike everywhere. NULL: none */
} hair_motion;

typedef struct hair_report {
  size_t size;
  int steps;
  int unsolved;                /* hairs times steps that ended above the tolerance */
  int through;                 /* points inside a body at the end */
  double rounds;               /* a step, mean */
  double seconds;              /* of work */
} hair_report;

typedef struct hair_solver hair_solver;
/* NULL if it can't, cloth_error() says why. The calls give CLOTH_OK, CLOTH_FAILED or CLOTH_STOPPED. */
CLOTH_API hair_solver *hair_new(const hair_scene *, const hair_options *);
CLOTH_API int hair_step(hair_solver *, const hair_motion *, hair_report *);
CLOTH_API void hair_read(const hair_solver *, double *position, double *velocity); /* 3 a point, either may be NULL */
CLOTH_API size_t hair_save(const hair_solver *, void *to, size_t room);            /* as cloth_save */
CLOTH_API int hair_load(hair_solver *, const void *from, size_t bytes);
CLOTH_API const char *hair_device(const hair_solver *);
CLOTH_API void hair_free(hair_solver *);
#ifdef __cplusplus
}
#endif
#endif
