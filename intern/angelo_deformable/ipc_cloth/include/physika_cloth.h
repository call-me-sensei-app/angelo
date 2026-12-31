/* SPDX-License-Identifier: MIT OR Apache-2.0
 * Physika's cloth for any program. SI units: metres, seconds, kilograms, newtons.
 *
 *   cloth_solver *s = cloth_new(&scene, &options);
 *   for (each frame) { cloth_step(s, &motion, &report); cloth_read(s, x, NULL); }
 *   cloth_free(s);
 *
 * Every array belongs to the caller and is copied, none is kept. A solver may be used from
 * any thread, by one at a time. Nothing here ends the program or lets an exception out.
 * Set `size` of a struct to its sizeof and the rest to zero: what is zero or NULL
 * then has the meaning given, also for members that a later version adds at the end. */
#ifndef PHYSIKA_CLOTH_H
#define PHYSIKA_CLOTH_H
#include <stddef.h>
#ifdef _WIN32
#define CLOTH_API __declspec(dllexport)
#else
#define CLOTH_API __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif

/* Per unit width of sheet, as textile tests report it. With all of density, warp, weft, shear and bending 0 it is a net:
 * points that weigh what `mass` says and are held by struts alone. Its triangles say where it touches. There one with
 * a corner twice is a wire between two points, one with the same corner three times a point by itself. */
typedef struct cloth_fabric {
  double density;              /* kg/m2 */
  double warp, weft, shear;    /* N/m */
  double linearity, load;      /* Kawabata's LT and the load it holds to, N/m. 0: 1 and 490 */
  double bend_warp, bend_weft; /* N m */
  double friction;             /* cloth on cloth */
  double thickness;            /* m, distance at which two layers rest */
  double drag;                 /* 1/s, slows each point in still air */
  double damping;              /* s, viscosity over stiffness */
  double flat;                 /* 1: wants to lie flat. 0: keeps the folds of `rest` */
  double grip;                 /* on bodies: times body_friction. 0: 1 */
} cloth_fabric;

/* A solid: a skin and what is in it, which keeps its volume. Where the skin is open, matter ends in a straight lid that
 * nothing touches, see cloth_full. As materials tests report it. */
typedef struct cloth_solid {
  double density;              /* kg/m3 */
  double young;                /* Pa, for small strains: Young's modulus */
  double poisson;              /* below 1/2: how little it can be compressed. 0: .49, as rubber, jelly and flesh. Foam has .1 to .3 */
  double damping;              /* s, viscosity over stiffness */
  double friction, thickness, grip, drag; /* of the skin, as in cloth_fabric */
  double size;                 /* m, side of the cubes that it is cut into. 0: as its skin and its thinnest part need */
} cloth_solid;

typedef struct cloth_scene {
  size_t size;
  int points, triangles, fabrics, seams, struts, body_points, body_triangles;
  const double *rest;             /* 3 a point: where the cloth is without tension */
  const double *start;            /* 3 a point, NULL: rest */
  const int *triangle;            /* 3 each */
  const double *grain;            /* 3 a triangle, warp direction at rest, NULL: x laid on it, y where x is square to it */
  const cloth_fabric *fabric;
  const int *fabric_of;           /* a triangle, NULL: the first */
  const double *shrink;           /* a triangle, size of its rest shape, NULL: 1. The same all over a solid */
  const double *hold;             /* a point: 0 free, below 0 follows its target exactly, above 0
                                     pulled to it by a spring of so many N/m. NULL: 0 */
  const int *seam;                /* 2 cloth points each, drawn together */
  const double *seam_force;       /* N, the most each draws with until it's closed. NULL: 490 N per m of seam, which none exceeds */
  const int *strut;               /* 2 cloth points each, a spring between them */
  const double *strut_length;     /* m at rest, NULL: as far apart as in `rest` */
  const double *strut_pull;       /* N/m when longer than that */
  const double *strut_push;       /* N/m when shorter */
  const unsigned char *ghost;     /* a triangle, what goes through it, added up: 1 cloth of its own fabric or its own solid, 2 bodies,
                                     4 other fabrics and solids. Its edges and points touch as long as a triangle at them does. NULL: 0 */
  const double *body;             /* 3 a point, at the start */
  const int *body_triangle;       /* 3 each */
  const double *body_friction;    /* a body point, against cloth */
  double body_thickness;          /* m, added to the cloth's own, both halved */
  const double *blown;            /* a triangle, share of the pressure that it feels, NULL: 1 */
  const double *between;          /* friction of each fabric and solid on each other, (fabrics + solids) squared, the fabrics first, and
                                     the same both ways. Below 0: they go through each other. NULL: the root of the product of theirs */
  int body_number;                /* which body this is, see cloth_load */
  /* What gives way, for good, when it carries more. NULL or 0: never. Cloth tears along edges that the caller has cut
     beforehand: with both ends of the two rims sewn (`seam`) and at the same place, they are one until then. */
  const double *seam_break;       /* a seam, N per m, once it's closed */
  const double *hold_break;       /* a point, N, held by a spring */
  const double *strut_break;      /* a strut, N, pulled */
  /* Solids among the cloth. Their triangles lie around them, parts of one may overlap. Points may be held and drawn as
     those of cloth, touch what they touch, and are read and moved with them. */
  const cloth_solid *solid;
  int solids;
  const int *solid_of;            /* a triangle, -1: cloth, else the skin of that solid, fabric_of doesn't count then. NULL: all cloth */
  const double *body_layer;       /* m, a body point: the same as body_thickness, which is then the least of them. NULL: all alike */
  const double *mass;             /* kg, a point, besides what its triangles weigh. NULL: 0. A point without a triangle needs it:
                                     it falls, may be held, drawn and hang on struts, and touches nothing */
  /* For nets above all, see cloth_fabric. */
  const double *drag;             /* 1/s, a point, instead of its fabric's. NULL: that */
  const double *strut_damping;    /* N s/m, a strut, against getting longer or shorter. NULL: 0 */
  const double *hold_damping;     /* N s/m, a point held by a spring, against moving otherwise than its target. NULL: 0 */
  const double *times;            /* 3 a triangle, how many times its fabric's stiffness it has: along the threads, in shear, in
                                     bending. For what changes from place to place, as painted stiffness. NULL: 1 */
  const double *away;             /* 2 a fabric, then 2 a solid: m that it stays from the surface of bodies, and what share of half their
                                     thickness, 0 to 1, comes on top. NULL: half its own thickness, and 1 */
  const int *same;                /* a point, the one that it is one with, or itself. They move as one, from where that one lies, and only that
                                     one is in triangles. For points next to nothing apart, as cutting leaves them. Bending is then computed in
                                     full numbers, a fifth slower on a card: also where a mesh has flat triangles and no such points, each
                                     one with itself, and beside solids no other way. NULL: neither */
} cloth_scene;

typedef struct cloth_options {
  size_t size;
  const char *device;             /* a name from cloth_devices. NULL: the first of them. It stays with that one: what it can't do
                                     is an error, and so is a card that fails */
  int threads;                    /* at most; 0: all cores this process may use. The same bits for any number on one machine;
                                     another processor or maths library rounds differently */
  int steps;                      /* that a call of cloth_step is cut into at least, 0: as the solver sees fit, none
                                     longer than 1/384 s on the processor, 1/768 s on a card */
  int count;                      /* 1: count what cuts through what after every call, see cloth_report */
  int (*go_on)(void *user);       /* asked several times a second during long work, 0 stops it. May be NULL */
  void *user;
} cloth_options;

/* What presses on a cloth. Several cloths of one scene are its unconnected pieces, each with a fabric of its own. */
typedef struct cloth_press {
  double push[3];                 /* N/m2 on cloth that faces it, however fast it goes already: (push . n) n, n its normal */
  double pressure;                /* Pa inside above outside. An open piece has its inside behind its triangles, counterclockwise from the front */
  double gas;                     /* Pa. Closed pieces press with pressure + gas (V0/V - 1), V0 their volume at the
                                     start: firmer as they are squeezed. 0: always with `pressure`. Air: 101325 + pressure.
                                     Open pieces whose rims are sewn together are one closed piece once these seams are
                                     closed, with V0 what was between them at the start */
  double filling;                 /* kg/m3 heavier than what is outside, in closed pieces: presses more further down */
  double more;                    /* Pa on top of `pressure` in closed pieces alone, as when more gas is put in than fits */
} cloth_press;

/* What happens until the next time, usually a frame. Held points and bodies go straight there. */
typedef struct cloth_motion {
  size_t size;
  double seconds;
  const double *target;           /* 3 a cloth point, read where hold isn't 0. NULL: stay */
  const double *body;             /* 3 a body point. NULL: stay */
  double gravity[3];              /* m/s2 */
  double wind[3], air;            /* m/s and kg/m3: a stream that cloth goes along with */
  const cloth_press *press;       /* one, or one a fabric if `presses` says so. NULL: none */
  int presses;                    /* 0 or 1: the same for all. Else as many as fabrics */
  const double *pull;             /* m/s2, 3 a cloth point, on top of gravity: any other field. NULL: none */
  const unsigned char *settle;    /* one a cloth point, not 0: its rest shape has jumped before this call, by `shrink`, by another
                                     `rest` or by a `start` elsewhere. What springs into it now keeps no speed beyond what pushes
                                     it. What hangs together with such a point goes along. NULL: none */
} cloth_motion;

typedef struct cloth_report {
  size_t size;
  int steps;                      /* taken */
  int unsolved;                   /* of them, ended above the tolerance */
  int crossed, through;           /* pairs of triangles that cut each other at the end: cloth and cloth, cloth and
                                     the body as given. Counted apart from all that solves, if options.count. Else -1 */
  double gap;                     /* m, smallest. -1: not measured, on a card */
  double seconds;                 /* of work */
  int parted;                     /* edges, seams, springs and struts that have given way since the start */
} cloth_report;

typedef struct cloth_solver cloth_solver;
enum { CLOTH_OK = 0, CLOTH_FAILED = 1, CLOTH_STOPPED = 2 };

/* NULL if it can't, cloth_error() says why. A setting the solver doesn't have is an error, never ignored. */
CLOTH_API cloth_solver *cloth_new(const cloth_scene *, const cloth_options *);
/* After CLOTH_FAILED or CLOTH_STOPPED the solver is as it was before the call. */
CLOTH_API int cloth_step(cloth_solver *, const cloth_motion *, cloth_report *);
/* How much room there is in the drawn skin of a solid now, over that at rest. -1 if there is no such solid. */
CLOTH_API double cloth_volume(const cloth_solver *, int solid);
CLOTH_API void cloth_read(const cloth_solver *, double *position, double *velocity); /* cloth points, either may be NULL */
/* How many cloth points belong to triangles that go through something now and have done so since the start: what the scene
 * begins with is drawn apart, but what is held there, or is as much on one side as on the other, may stay. `point`, one a
 * cloth point, or NULL: 1 for those. -1 if it can't, cloth_error() says why. */
CLOTH_API int cloth_tangled(cloth_solver *, unsigned char *point);
/* Everything that the next step depends on. Returns the bytes needed, writes if there is room.
 * It may be loaded into a solver whose scene has other fabrics, holds, or other values: that is
 * how a setting changes on the way. Points and triangles have to be the same, and those of the body, too, unless
 * it has another body_number: then the cloth goes on and meets that one, or none, from where the scene has it.
 * What is loaded goes on as the same cloth, but not always to the last bit. */
CLOTH_API size_t cloth_save(const cloth_solver *, void *to, size_t room);
CLOTH_API int cloth_load(cloth_solver *, const void *from, size_t bytes);
CLOTH_API void cloth_free(cloth_solver *);

/* How many times to cut every triangle of the cloth into four before it is given to cloth_new, so that it can show the
 * folds of its fabric: 0 if it is fine enough. A cell can't show a fold smaller than itself, and what it can't show looks
 * like cloth that has shrunk. Show the finer mesh too: the coarse one drawn through some of its points crosses what
 * the fine one lies against. Reads rest, triangle, fabric and fabric_of only. -1 if it can't, cloth_error() says why. */
CLOTH_API int cloth_cuts(const cloth_scene *);

/* How many of these triangles go through how many of the others, in pairs that share no side. For whoever draws other triangles than
 * were computed, as a program does that cuts bent quads anew. -1 if it can't. */
CLOTH_API int cloth_crossed(const double *position, int points, const int *triangle, int triangles, const int *other, int others);

/* Which triangles of a mesh have something inside behind them, so that they can be the skin of a solid: those that close around it but
 * for small openings, and what lies in there. Not a sheet, a shallow bowl or a wire. Writes 1 or 0 for each to `full` and to `volume`,
 * m3, how much there is. Points at the same place count as one, and it doesn't matter which way a triangle looks. Returns how
 * many, -1 if it can't. */
CLOTH_API int cloth_full(int points, const double *position, int triangles, const int *triangle, unsigned char *full, double *volume);

CLOTH_API const char *cloth_error(void);   /* last one of this thread, in plain words */
CLOTH_API const char *cloth_version(void); /* changes when results may. Two equal runs of one version may still differ by rounding */
/* What does the work: a name from cloth_devices. */
CLOTH_API const char *cloth_device(const cloth_solver *);
CLOTH_API const char *cloth_devices(void); /* a line each, best first: the name, a tab, what it is */
CLOTH_API int cloth_preparing(void);       /* 1 while a call waits for the card's driver to make our kernels ready. That takes up to a minute, once for
                                              each version of the driver, and only on cards for which the library doesn't bring them. go_on ends the wait */
CLOTH_API void cloth_leave(void);          /* before a program ends: if go_on has ended such a wait, the driver is still at it, and this waits for it */
CLOTH_API const char *cloth_trouble(void); /* why no card is among them though the machine has something from NVIDIA, and what helps. "": all is well */

/* For a host that can't have a second thread of Python at work while it works itself: Blender with Python below 3.12 reads an
 * overridden context without taking its turn when any thread holds the interpreter, and crashes. The threads that call
 * cloth_new, _step and _load, and those of hair, then compute on, but come back from there only while the gate is open.
 * The host's thread calls the ones on the left, the workers the others. */
CLOTH_API void cloth_gate_expect(int more);  /* 1 before a worker is started, -1 after it was joined */
CLOTH_API void cloth_gate_open(void);        /* also lets in all that wait, and wakes those that rest */
CLOTH_API int cloth_gate_shut(double seconds); /* 1 as soon as no worker is in, 0 if that takes longer. It's shut either way */
CLOTH_API void cloth_gate_worker(void);      /* first of all: this thread is one. It counts as in */
CLOTH_API long long cloth_gate_turn(void);   /* how often it was opened */
CLOTH_API void cloth_gate_rest(long long turn, double seconds); /* outside, until it was opened after that turn, or so long if it isn't shut */
CLOTH_API void cloth_gate_pause(double seconds); /* the same for a thread that isn't ours: outside until it is opened again, or so long if nobody opens it. Expected before, as a worker */
CLOTH_API void cloth_gate_last(const int *flag); /* the last call of a worker: outside, until the flag is 2 and the gate was opened */
CLOTH_API int cloth_going(void *flag);       /* a go_on that asks no Python: whether the int at `user` is 1 */
#ifdef __cplusplus
}
#endif
#endif
