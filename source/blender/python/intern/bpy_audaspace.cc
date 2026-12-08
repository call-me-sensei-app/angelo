/* SPDX-FileCopyrightText: 2009-2011 Jörg Hermann Müller
 * SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#include "bpy_audaspace.hh"

#ifdef WITH_AUDASPACE_PY

#  include "BKE_sound.hh"

#  include "RNA_prototypes.hh"

#  include "bpy_angelo_guard_confine.hh"

#  include <python/PyAPI.h>
#  include <python/PySound.h>

namespace blender {

static PyObject *AUD_getSoundFromPointer(PyObject * /*self*/, PyObject *args)
{
  PyObject *res = nullptr;
  if (PyArg_Parse(args,
                  "O" /* `pointer` */
                  ":_sound_from_pointer",
                  &res))
  {
    if (res) {
      /* The `Sound` itself; a number only outside a confined script. */
      void *data = BPY_angelo_guard_data_arg(res, RNA_Sound, "aud._sound_from_pointer");
      if (data == nullptr) {
        return nullptr;
      }
      AUD_Sound sound = BKE_sound_get_factory(data);
      if (sound) {
        Sound *obj = (Sound *)Sound_empty();
        if (obj) {
          obj->sound = new AUD_Sound(sound);
          return (PyObject *)obj;
        }
      }
    }
  }
  Py_RETURN_NONE;
}

static PyMethodDef meth_sound_from_pointer[] = {
    {"_sound_from_pointer",
     (PyCFunction)AUD_getSoundFromPointer,
     METH_O,
     "_sound_from_pointer(sound)\n\n"
     "Returns the corresponding :class:`Factory` object.\n\n"
     ":param sound: The sound (its ``as_pointer()`` number is accepted only outside an agent script).\n"
     ":type sound: :class:`bpy.types.Sound`\n"
     ":return: The corresponding :class:`Factory` object.\n"
     ":rtype: :class:`Factory`"}};

PyObject *BPyInit_audaspace()
{
  PyObject *module = PyInit_aud();
  if (module == nullptr) {
    printf("Unable to initialize audio\n");
    return nullptr;
  }

  PyModule_AddObject(
      module, "_sound_from_pointer", PyCFunction_New(meth_sound_from_pointer, nullptr));
  PyDict_SetItemString(PyImport_GetModuleDict(), "aud", module);

  return module;
}

}  // namespace blender

#endif  // WITH_AUDASPACE_PY
