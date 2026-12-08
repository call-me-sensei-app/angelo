Pipeline libraries under the script confinement
================================================

Agent scripts use USD, OpenImageIO, OpenEXR, OpenVDB, MaterialX, OpenColorIO, OpenTimelineIO, OSL queries
(``oslquery``), Audaspace (``aud``) and Mantaflow (``manta``) on their own files. Every file one of these libraries
opens by a path is judged like Python's ``open`` (:doc:`script_confinement`): a private folder is refused for reading
and writing, a startup or tool-output folder for writing. The maintainer's rule: never trade usability, so these
modules are gated per entry point instead of refused on import.

Only modules with no entry point to judge stay refused on import while confined (``NATIVE_FILE_MODULES`` in
``bpy_angelo_guard_confine_native.hh``): ``_dbm``, ``_gdbm``, ``readline``, Tk, curses, the ``_interpreters``
family and ``_lsprof``.

USD: the confined resolver
--------------------------

USD reads layers that composition reaches (sublayers, references, payloads, a ``.mtlx`` referenced from a stage),
often on its worker threads, and Blender's own USD import and export share the same library as the ``pxr`` modules.
So the gate is USD's primary asset resolver (``source/blender/io/usd/usd_confined_resolver.hh``), the default
resolver with four entry points judged while any confined script runs:

* ``Resolve`` and ``ResolveForNewAsset``: a refused path does not resolve. Readers that open a resolved path
  themselves (usdMtlx reads a ``.mtlx`` on disk with MaterialX; the usdz writer maps a dependency's file) never see
  it, and the resolver's error carries the confinement's reason.
* ``OpenAsset`` and ``OpenAssetForWrite``: a resolved path a script builds directly (``Ar.ResolvedPath``) is judged
  too.
* Resolving a ``.mtlx`` judges every file its XIncludes reach, since MaterialX follows them outside Ar.

The resolver is declared by a resource plugin (``io/usd/plugin/blenderConfinedResolver``, installed beside USD's
plugins) and defined with its factory in Blender's code. The confinement makes USD's resolver at install, before
any script, naming the confined one as USD's preferred resolver (another primary resolver plugin in the environment
would otherwise win when its type name sorts first), so no environment a script sets later
(``PXR_AR_DISABLE_PLUGIN_RESOLVER``) decides which resolver USD uses.

If the resolver is still not the confined one (its plugin missing from an install, ``PXR_AR_DISABLE_PLUGIN_RESOLVER``
in the person's environment), nothing USD does is judged, so no USD is a confined script's (fail closed): its modules
can't be made while confined; every ``pxr`` binding (one Boost.Python function type: functions, methods,
constructors, property accessors) refuses a confined frame, whichever module or object reached it; and Blender's own
USD entry points refuse while a confined region runs (``confined_resolver_refusal``: the USD import and export
operators, a USD cache file, which then opens nothing, and Hydra's engines).

USD worker threads hold no GIL and no confinement of their own, so while any confined region runs every asset USD
touches is judged, Angelo's own concurrent USD work included (it never touches private folders).

``pxr`` entry points gated in Python as well: the openers that name a file (``Usd.Stage.Open``/``CreateNew``/
``Export``, ``Sdf.Layer.FindOrOpen``/``CreateNew``/``Export``/``Import``, the zip files), so the refusal is the
confinement's own exception; and those that bypass Ar: ``Sdf.Layer._WriteDataFile``, ``Sdf.ZipFileWriter``
(``CreateNew``, ``AddFile``), ``UsdUtils.CreateNewUsdzPackage``, reports and traces written to a path,
``Tf.TouchFile``. ``Plug.Registry.RegisterPlugins`` is refused (it loads native code from the folder).

The other libraries
-------------------

``bpy_angelo_guard_confine_pipeline_table.cc`` lists every file entry point: where it is defined, how it is held (a
module function, a method, a static or class method, ``__init__`` or a static type's ``tp_new``) and which arguments
name files. A gate calls the binding with exactly what it judged: a path read once from an ``os.PathLike`` (or a list
of folders read from an iterable) is handed on as plain text, never the script's object, which the binding would read
again. A static type's gated ``tp_init``/``tp_new`` slot does the same, and its own ``__init__`` descriptor (however
it is reached: ``Type.__init__``, a subclass's ``super().__init__``) calls the gated slot
(``bpy_angelo_guard_confine_pipeline_slots.cc``); so does a subclass readied before the gates went in, at any depth,
unless it overrides the slot. The bundled legacy OpenEXR's ``InputFile`` and ``OutputFile`` free an object of a
garbage-collected subclass with the wrong allocator, which corrupts the heap: a confined construction of such a
subclass (a Python class, made before the gates or by the script) is refused before the library makes the object
(``LIBRARY_SUBCLASS``). The restriction names those two bindings by their rows, each checked against the library under
Python's ``-X dev`` allocator checks; another binding's subclasses are made as usual. The trampolines are a fixed
pool: a gated static type the pool has no room for takes an overflow slot, which refuses every confined
construction of it (its arguments can't be judged) and constructs as usual for Angelo's own code, so the type is
never open to a confined caller, whenever one reaches it; other scripts keep running. ``ANGELO_GUARD_SLOT_POOL``
shrinks the pool for a test (never enlarges it). Gates go in when the library's extension module is made, however it is imported (``importlib``
raises no ``import`` event for a module itself) and for modules Angelo or the person loaded before any script:
``_imp.create_dynamic``/``exec_dynamic`` and their builtin twins are wrapped on top of the confinement's own. The
originals stay in C. ``bpy_angelo_guard_confine_pipeline_special.cc`` handles the files a library finds by itself:

* **A name searched in folders** (OSL queries, OpenImageIO's ``ImageCache``/``TextureSystem`` and the shared cache
  ``ImageBuf`` uses, MaterialX's readers): the name, and the name in each folder, are judged; a search path
  attribute's folders are judged when set.
* **Plugin search paths** (OpenImageIO's ``plugin_searchpath``, as an attribute or an argument) load native code:
  refused when not empty.
* **MaterialX XIncludes**: a confined read's options hold the gated reader, so every included file is judged where
  MaterialX finds it; ``XmlReadOptions.readXIncludeFunction`` gives a confined script the gated reader too.
* **OpenColorIO LUTs** are read when a processor is made, through a configuration's search paths and working
  folder: a confined call's configurations (``getProcessor``, ``GetProcessorFromConfigs``, a ``Baker``,
  ``GroupTransform.write``, ``SetCurrentConfig``) are copies whose LUTs are read through a judging IO proxy
  (OpenColorIO's ``ConfigIOProxy``), so the path OpenColorIO resolved is judged before any byte is read.
  ``$OCIO`` is judged where a call reads it.
* **OpenImageIO's color operations** use OpenColorIO without the proxy, so a confined one uses only OpenImageIO's own
  default configuration: its color space, display, view, look and named transform names resolve there. That holds
  only while the environment is as the first region found it (OpenColorIO's ``SetEnvVariable``/``UnsetEnvVariable``
  are refused like ``os.putenv``; any other native change refuses every OpenImageIO color operation), and while
  ``$OCIO``, unless built in, names a file no script may write, outside every private folder, whose search folders
  are outside them too (else every OpenImageIO color operation is refused while confined). A configuration, a
  context or an option of the script's own is refused (``colorconfig``, ``context_key``/``context_value``, any
  ``ColorConfig`` argument, ``ColorConfig`` of anything but a built-in URI, the caches' ``colorconfig`` and
  ``options`` attributes, ``make_texture``'s ``maketx:colorconfig``), and so are calls that collect or merge files
  the library finds by itself (``Config.archive``, ``ConfigMerger.mergeConfigs``, ``ConfigMergingHelpers``), a
  script's own IO proxy (``CreateFromConfigIOProxy``, ``setConfigIOProxy``) and ``SetCurrentConfig`` (the process's
  current configuration outlives the script). The LUT ``ociofiletransform`` names, in every overload, is first made
  as a ``FileTransform`` in the default configuration in OpenColorIO's module with the proxy, judged; when that
  configuration can't be made the call is refused. A cache's ``substitute_image`` and ``make_texture``'s
  ``maketx:mipimages`` are judged as files in the cache's search path. A built-in configuration URI (``ocio://``)
  reads no file and is never judged as one. A configuration holder (``MixingColorSpaceManager``,
  ``ColorSpaceMenuParameters``) is given the judged copy wherever it takes one.
* **Every call classified.** Each callable of PyOpenColorIO's, OpenImageIO's, OpenEXR's and MaterialX's extension
  modules (module and submodule functions, each class's methods, static and class methods, constructors, property
  setters, nested classes) is judged by a row of the table, allowed by the audit (``assets/colour_audited.json``,
  built by ``scripts/angelo/colour_audit.py`` from the libraries' own signatures: nothing in it can name a file, a
  folder, a configuration, a context or code, or it was reviewed to keep a name in memory or work on a file already
  opened), or refused while confined (``bpy_angelo_guard_confine_pipeline_unclassified.cc``). So a call the rows and
  the audit missed fails closed. A call that takes an object steering a later read (a filename resolver, an image or
  geometry handler or loader, a library's options) counts as naming files, and so does a document or element given to
  MaterialX's shader generators and renderers (they load what it names), which allow only calls that take none of
  these. Each audited callable is listed with the digest of the signatures it was reviewed with, for its module's
  version (MaterialX's own ``getVersionString()`` for its modules): a changed signature or another version of a
  library is refused until the audit is rebuilt (``tests/python/angelo_agent/colour_enumeration.py`` lists them). A
  signature holds its default arguments, which differ by platform (MaterialX's path list separator), so the audit is
  built from the enumeration of every platform Angelo ships on (macOS, Linux and Windows), each holding its core
  modules' callables, says so, and the builder refuses to write one without them (``test_native_colour_audit``).
  Calls that read the process environment into what they return (OpenColorIO's ``loadEnvironment`` and
  ``getCurrentContext``, MaterialX's ``getEnvironmentPath``) are refused, and so is every call of MaterialX's renderer
  modules (GLSL, Metal, OSL), which are not reviewed yet. A
  table row always wins over the audit, so a row that is missing leaves its call refused. A base class's binding of a
  method a subclass's own binding gates is refused too, since the library would run the subclass's implementation
  for it. Every colour module is walked, also one loaded before the confinement; a callable that can't be gated
  leaves every confined run refused, and a module a script first imports is refused then too, never returned with a
  callable open. A library that calls back into its own gated binding (a trampoline class's Python override lookup)
  gets an error, never a loop. The pipeline suite walks the same modules in the app and fails on any callable
  neither gated nor audited, and on any audited callable whose signature or module version the build doesn't match;
  it writes the build's own enumeration beside its report, so each platform's can be merged in.
* **Stated limits.** Absolute file references inside the person's own ``$OCIO`` configuration are the person's
  choice and read as written. ``ociofiletransform``'s LUT is judged where OpenColorIO resolves it, and OpenImageIO
  resolves it again natively; files changing between the two are a stated limit (the helper-process isolation is
  the structural fix). A default configuration whose search path uses context variables is not checked, so the
  calls that use it are refused.
* **Calls that crash the bundled library** are refused while confined, so a script can't end the person's session:
  OpenImageIO 3.1's ``TextureSystem.imagespec`` crashes for any file that exists. The refusal
  names ``ImageInput.open(path).spec()`` and ``ImageCache.get_imagespec(path)`` instead. An ImageCache's or
  TextureSystem's ``getattribute`` of a name its binding crashes reading back (``substitute_image``) is refused
  too; any other name is read as usual.
* **OpenImageIO objects prepared outside a script.** A cache whose ``substitute_image`` was set before the script ran
  reads that image in place of the ones a confined read names (a substitute the script sets is judged where it is
  set), and a file-backed ``ImageBuf`` made outside a script opens its file lazily, in its own methods and in the
  ``ImageBufAlgo`` functions that read it, unjudged. Both need an object Angelo's own code or an add-on prepared and
  a script then reaches; Angelo itself sets no substitute image and hands scripts no such buffer.
* **A file argument Angelo can't read as a path** (a ``bytearray``, text holding a null character, an
  ``os.PathLike`` that fails) is refused, never taken as naming nothing; an ``os.PathLike`` or iterable of folders
  is read once and the library is called with the text that was judged.
* **The color judges use only the libraries' own code.** What the OpenColorIO, OpenImageIO and MaterialX judges
  call (``Config``'s copy, proxy and processor methods, ``Baker``'s, ``FileTransform``'s constructor, the IO
  proxy's base class, ``ColorConfig.configname``, the caches' ``getattribute``, ``ImageSpec``'s string attributes,
  MaterialX's path classes' ``asString`` and its read options) is held in C as each module made it, taken before
  its gates are installed, and called only on objects of the library's own classes, checked by their MRO
  (``PyObject_TypeCheck``). The judges construct those classes with the class's own constructor, never through
  their metaclass; the judging proxy's class is immutable and its instances have no attributes of their own. A
  gated module's own classes (its package's, nested ones included) and the metaclass they share refuse a confined
  change, other than that package's own definition as it is imported (``bpy_angelo_guard_confine_pipeline_sealed.cc``);
  an extension's native initialization counts as that definition only under the frame it began with, and only for
  classes of its own package sealed during it. An object's class can't be changed, while confined, to or from a
  gated module's class. Every ``Config`` method that makes a processor (``getProcessor``, ``isColorSpaceLinear``,
  ``getCacheID``, ``IdentifyBuiltinColorSpace``, ``IdentifyInterchangeSpace``) is gated alike.
* **Mantaflow** publishes no signatures: every string argument of a save or load is judged as a path.

OpenTimelineIO's adapters and plugins are Python (audited by the hook); its core's JSON file functions are gated.

Tests
-----

* ``test_blender_confinement_pipeline`` (in the app): each library's ordinary work on a project folder (Blender's USD
  import and export, ``importlib``); private paths named directly refused; private files reached through
  composition, XIncludes, LUT search paths, a symbolic link, a relative path and usdz packaging never read; USD's
  resolver confined; every file-like entry point of the bundled libraries classified (``native_inventory.PIPELINE_*``,
  each gated one called with a private path).
* ``test_blender_confinement_usd_unconfined@no_plugin_resolver`` (in the app, USD on its default resolver): ``Ar``,
  an in-memory stage composing a private sublayer, a stage opened by path, the USD operators, a USD cache file and
  Hydra are refused to a confined script while Angelo's own USD works; a child Angelo whose environment declares
  another primary resolver plugin still uses the confined one.
* ``test_blender_confinement_escapes``: every bundled extension module classified; the refused list matches C.

Upstream issues seen while testing
----------------------------------

Not caused by the confinement; they reproduce in the app's bundled Python with Angelo off.

* **OpenImageIO 3.1: ``TextureSystem.imagespec()`` crashes** (segmentation fault) on an existing image. Repro:
  ``blender --background --factory-startup --python-expr "import OpenImageIO as o; buf = o.ImageBuf(o.ImageSpec(4,
  4, 3, 'float')); buf.write('/tmp/a.exr'); o.TextureSystem(False).imagespec('/tmp/a.exr')"``, or the same in
  ``<install>/5.3/python/bin/python3.13`` with the app's ``site-packages`` and ``lib`` on the path. The binding
  copies the ``ImageSpec`` the texture system returns (``py_texturesys.cpp``, ``imagespec``). Report upstream.
* **OpenImageIO 3.1: reading ``substitute_image`` back crashes** (segmentation fault), set or not, on an ImageCache
  or a TextureSystem. Repro: ``import OpenImageIO as o; o.ImageCache(True).getattribute('substitute_image')`` in
  the bundled Python. The attribute is a ``ustring`` the binding's ``getattribute`` can't return. Report upstream.
* **Mantaflow aborts when a solver is freed before its grids**: ``Manta::FluidSolver::~FluidSolver`` throws
  (``fluidsolver.cpp:33``) and the C++ runtime terminates. Repro: ``import manta; s = manta.Solver(name='x',
  gridSize=manta.vec3(8, 8, 8), dim=3); g = s.create(manta.RealGrid); del s`` then let ``g`` be freed (a script's
  namespace freed in that order does it). Free grids before their solver.

What is not covered
-------------------

* **A library's own I/O behind an entry point no inventory names**: the inventory lists entry points by name; a
  library update that adds a file entry point with an unusual name is caught only if its name says files.
* **A plugin a library loads on its own** from folders set before the script (an OpenImageIO plugin path the person
  set): plugin paths are refused to scripts, not audited when Angelo set them.
