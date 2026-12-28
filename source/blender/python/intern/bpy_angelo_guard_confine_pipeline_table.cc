/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Every pipeline library's file entry point (doc/angelo/script_confinement_pipeline.rst): where it is defined, how
 * it is held, and which arguments name files. `native_inventory.PIPELINE` (test_blender_confinement_pipeline)
 * classifies every entry point the bundled libraries expose against this table and calls each gated one with a
 * private path.
 *
 * USD reads and writes assets through the confined resolver (io/usd/usd_confined_resolver.hh) whatever the entry
 * point; its rows here are the entry points that open files outside Ar (the usdz writer, data files, reports), load
 * native code (Plug), or name a file directly (so the refusal is the confinement's own exception).
 */

#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

#define F Kind::Function
#define M Kind::Method
#define S Kind::Static
#define C Kind::ClassMethod
#define I Kind::Init
#define N Kind::New
#define R(p, k) Arg{p, k, Role::Read}
#define W(p, k) Arg{p, k, Role::Write}
#define D(p, k) Arg{p, k, Role::Folders}
#define P(p, k) Arg{p, k, Role::Native}
#define O(p, k) Arg{p, k, Role::None}
#define AR Arg{-1, nullptr, Role::AnyRead}
#define AW Arg{-1, nullptr, Role::AnyWrite}
#define NONE Arg{-1, nullptr, Role::None}
#define G(module, owner, name, kind, a0, a1, a2, special) \
  Gate{module, owner, name, kind, {a0, a1, a2}, Special::special, nullptr, nullptr, nullptr, nullptr, nullptr}

Gate gates[] = {
    /* USD. */
    G("pxr.Usd._usd", "Stage", "Open", S, R(0, "filePath"), NONE, NONE, None),
    G("pxr.Usd._usd", "Stage", "OpenMasked", S, R(0, "filePath"), NONE, NONE, None),
    G("pxr.Usd._usd", "Stage", "CreateNew", S, W(0, "identifier"), NONE, NONE, None),
    G("pxr.Usd._usd", "Stage", "Export", M, W(0, "filename"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "FindOrOpen", S, R(0, "identifier"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "OpenAsAnonymous", S, R(0, "layerPath"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "CreateNew", S, W(0, "identifier"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "Export", M, W(0, "filename"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "Import", M, R(0, nullptr), NONE, NONE, None),
    G("pxr.Sdf._sdf", "Layer", "_WriteDataFile", M, W(0, nullptr), NONE, NONE, None),
    G("pxr.Sdf._sdf", "ZipFile", "Open", S, R(0, "filePath"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "ZipFileWriter", "CreateNew", S, W(0, "filePath"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "ZipFileWriter", "AddFile", M, R(0, "filePath"), NONE, NONE, None),
    G("pxr.Sdf._sdf", "CrateInfo", "Open", S, R(0, "fileName"), NONE, NONE, None),
    G("pxr.UsdUtils._usdUtils", nullptr, "CreateNewUsdzPackage", F, R(0, "assetPath"), W(1, "usdzFilePath"), NONE,
      None),
    G("pxr.UsdUtils._usdUtils", nullptr, "CreateNewARKitUsdzPackage", F, R(0, "assetPath"), W(1, "usdzFilePath"),
      NONE, None),
    G("pxr.UsdAppUtils._usdAppUtils", "FrameRecorder", "Record", M, W(3, "outputImagePath"), NONE, NONE, None),
    G("pxr.Glf._glf", "DrawTarget", "WriteToFile", M, W(1, "filename"), NONE, NONE, None),
    G("pxr.Tf._tf", nullptr, "TouchFile", F, W(0, "fileName"), NONE, NONE, None),
    G("pxr.Tf._tf", "MallocTag.CallTree", "Report", M, W(0, "fileName"), NONE, NONE, None),
    G("pxr.Tf._tf", "MallocTag.CallTree", "LoadReport", M, R(0, "fileName"), NONE, NONE, None),
    G("pxr.Tf._tf", "ScriptModuleLoader", "WriteDotFile", M, W(0, nullptr), NONE, NONE, None),
    G("pxr.Trace._trace", "Reporter", "Report", M, W(0, nullptr), NONE, NONE, None),
    G("pxr.Trace._trace", "Reporter", "ReportChromeTracingToFile", M, W(0, nullptr), NONE, NONE, None),
    G("pxr.Trace._trace", "Reporter", "LoadReport", S, R(0, "fileName"), NONE, NONE, None),
    G("pxr.UsdMtlx._usdMtlx", nullptr, "_TestFile", F, R(0, "pathname"), NONE, NONE, None),
    G("pxr.UsdProfiles._usdProfiles", "ProfileRegistry", "_TestLoadFromFile", S, R(0, "filePath"), NONE, NONE,
      None),
    G("pxr.Plug._plug", "Registry", "RegisterPlugins", M, NONE, NONE, NONE, Refuse),
    G("pxr.Sdr._sdr", nullptr, "FsHelpersDiscoverFiles", F, D(0, nullptr), NONE, NONE, None),

    /* OpenImageIO. */
    G("OpenImageIO.OpenImageIO", nullptr, "attribute", F, NONE, NONE, NONE, OiioAttribute),
    G("OpenImageIO.OpenImageIO", "ImageInput", "open", S, R(0, "filename"), NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "create", S, R(0, "filename"), P(1, "plugin_searchpath"), NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "valid_file", M, R(0, nullptr), NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "close", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_image", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_scanline", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_scanlines", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_tile", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_tiles", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_native_deep_image", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_native_deep_scanlines", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "read_native_deep_tiles", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageInput", "seek_subimage", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "create", S, W(0, "filename"), P(1, "plugin_searchpath"), NONE,
      None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "open", M, W(0, "filename"), NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "close", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_image", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_scanline", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_scanlines", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_tile", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_tiles", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_deep_image", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_deep_scanlines", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "write_deep_tiles", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "copy_image", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageOutput", "set_thumbnail", M, NONE, NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageBuf", "__init__", I, R(0, "name"), NONE, NONE, OiioSharedName),
    G("OpenImageIO.OpenImageIO", "ImageBuf", "reset", M, R(0, "name"), NONE, NONE, OiioSharedName),
    G("OpenImageIO.OpenImageIO", "ImageBuf", "init_spec", M, R(0, "filename"), NONE, NONE, OiioSharedName),
    G("OpenImageIO.OpenImageIO", "ImageBuf", "write", M, W(0, "filename"), NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "make_texture", S, R(1, "filename"), W(2, "outputfilename"), NONE,
      OiioMakeTexture),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "render_text", S, R(5, "fontname"), NONE, NONE, None),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "text_size", S, R(2, "fontname"), NONE, NONE, None),
    /* Color operations: the names after the ImageBufs (`dst, src` or `src`) resolve in the default configuration;
     * every overload's later text argument is a context or a configuration (O(names): how many names come first). */
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "ociofiletransform", S, O(1, "name"), NONE, NONE, OiioLut),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "colorconvert", S, O(2, nullptr), NONE, NONE, OiioColorOp),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "ociodisplay", S, O(4, nullptr), NONE, NONE, OiioColorOp),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "ociolook", S, O(3, nullptr), NONE, NONE, OiioColorOp),
    G("OpenImageIO.OpenImageIO", "ImageBufAlgo", "ocionamedtransform", S, O(1, nullptr), NONE, NONE, OiioColorOp),
    G("OpenImageIO.OpenImageIO", "ColorConfig", "__init__", I, NONE, NONE, NONE, OiioColorConfig),
    /* OpenImageIO's own default configuration, made natively: held to the regions' environment as the rest. */
    G("OpenImageIO.OpenImageIO", nullptr, "equivalent_colorspace", F, NONE, NONE, NONE, OiioDefaultConfig),
    G("OpenImageIO.OpenImageIO", nullptr, "set_colorspace", F, NONE, NONE, NONE, OiioDefaultConfig),
    G("OpenImageIO.OpenImageIO", "ImageSpec", "set_colorspace", M, NONE, NONE, NONE, OiioDefaultConfig),
    G("OpenImageIO.OpenImageIO", nullptr, "set_colorspace_rec709_gamma", F, NONE, NONE, NONE, OiioDefaultConfig),
    G("OpenImageIO.OpenImageIO", "ColorConfig", "default_colorconfig", S, NONE, NONE, NONE, OiioDefaultConfig),
    G("OpenImageIO.OpenImageIO", "ImageCache", "attribute", M, NONE, NONE, NONE, OiioCacheAttribute),
    /* Reading some attributes back crashes the bundled binding (`substitute_image`, a ustring it can't return). */
    G("OpenImageIO.OpenImageIO", "ImageCache", "getattribute", M, NONE, NONE, NONE, OiioCrashAttribute),
    G("OpenImageIO.OpenImageIO", "ImageCache", "get_imagespec", M, R(0, "filename"), NONE, NONE, OiioCacheName),
    G("OpenImageIO.OpenImageIO", "ImageCache", "get_pixels", M, R(0, "filename"), NONE, NONE, OiioCacheName),
    G("OpenImageIO.OpenImageIO", "ImageCache", "get_cache_dimensions", M, R(0, "filename"), NONE, NONE,
      OiioCacheName),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "attribute", M, NONE, NONE, NONE, OiioCacheAttribute),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "getattribute", M, NONE, NONE, NONE, OiioCrashAttribute),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "texture", M, R(0, "filename"), NONE, NONE, OiioCacheName),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "texture3d", M, R(0, "filename"), NONE, NONE, OiioCacheName),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "environment", M, R(0, "filename"), NONE, NONE, OiioCacheName),
    /* Crashes OpenImageIO 3.1 (the bundled 3.1.16) for any file that exists, with no Angelo code loaded
     * (TextureSystem(True or False).imagespec(name), every subimage; reported upstream): refused while confined. */
    G("OpenImageIO.OpenImageIO", "TextureSystem", "imagespec", M, NONE, NONE, NONE, RefuseCrash),
    G("OpenImageIO.OpenImageIO", "TextureSystem", "inventory_udim", M, R(0, "filename"), NONE, NONE, OiioCacheName),

    /* OpenVDB. */
    G("openvdb", nullptr, "read", F, R(0, "filename"), NONE, NONE, None),
    G("openvdb", nullptr, "readAll", F, R(0, "filename"), NONE, NONE, None),
    G("openvdb", nullptr, "readAllGridMetadata", F, R(0, "filename"), NONE, NONE, None),
    G("openvdb", nullptr, "readGridMetadata", F, R(0, "filename"), NONE, NONE, None),
    G("openvdb", nullptr, "readMetadata", F, R(0, "filename"), NONE, NONE, None),
    G("openvdb", nullptr, "write", F, W(0, "filename"), NONE, NONE, None),

    /* MaterialX: readers judge their file against the search path, and their XIncludes. */
    G("MaterialX.PyMaterialXFormat", nullptr, "readFromXmlFileBase", F, R(1, "filename"), D(2, "searchPath"),
      O(3, "readOptions"), MxRead),
    G("MaterialX.PyMaterialXFormat", nullptr, "readFromXmlString", F, NONE, D(2, "searchPath"), O(3, "readOptions"),
      MxXInclude),
    G("MaterialX.PyMaterialXFormat", nullptr, "loadLibrary", F, R(0, "file"), D(2, "searchPath"),
      O(3, "readOptions"), MxRead),
    G("MaterialX.PyMaterialXFormat", nullptr, "loadLibraries", F, D(0, "libraryFolders"), D(1, "searchPath"),
      O(4, "readOptions"), MxRead),
    G("MaterialX.PyMaterialXFormat", nullptr, "loadDocuments", F, R(0, "rootPath"), D(1, "searchPath"),
      O(6, "readOptions"), MxRead),
    G("MaterialX.PyMaterialXFormat", nullptr, "writeToXmlFile", F, W(1, "filename"), NONE, NONE, None),
    G("MaterialX.PyMaterialXFormat", nullptr, "readFile", F, R(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXFormat", "FilePath", "createDirectory", M, W(-1, nullptr), NONE, NONE, MxSelf),
    G("MaterialX.PyMaterialXFormat", "FilePath", "getFilesInDirectory", M, R(-1, nullptr), NONE, NONE, MxSelf),
    G("MaterialX.PyMaterialXFormat", "FilePath", "getSubDirectories", M, R(-1, nullptr), NONE, NONE, MxSelf),
    /* Whether a path is there, or a folder: what they answer is a fact about a file (review-ocio-judge-r4, SHOULD-5). */
    G("MaterialX.PyMaterialXFormat", "FilePath", "exists", M, R(-1, nullptr), NONE, NONE, MxSelf),
    G("MaterialX.PyMaterialXFormat", "FilePath", "isDirectory", M, R(-1, nullptr), NONE, NONE, MxSelf),
    G("MaterialX.PyMaterialXRender", "*", "acquireImage", M, R(0, "filePath"), NONE, NONE, None),
    G("MaterialX.PyMaterialXRender", "*", "loadImage", M, R(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXRender", "*", "saveImage", M, W(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXRender", "*", "loadGeometry", M, R(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXRender", "*", "load", M, R(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXRender", "ImageHandler", "setSearchPath", M, D(0, nullptr), NONE, NONE, None),
    G("MaterialX.PyMaterialXGenShader", "GenContext", "registerSourceCodeSearchPath", M, D(0, nullptr), NONE, NONE,
      None),

    /* OpenColorIO. */
    G("PyOpenColorIO.PyOpenColorIO", "Config", "CreateFromFile", S, O(0, "fileName"), NONE, NONE, OcioFile),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "CreateFromEnv", S, NONE, NONE, NONE, OcioEnv),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "GetCurrentConfig", F, NONE, NONE, NONE, OcioEnv),
    /* The process's current configuration outlives the script (every later reader's): refused while confined. */
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "SetCurrentConfig", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", "ConfigMerger", "CreateFromFile", S, R(0, "filepath"), NONE, NONE, None),
    G("PyOpenColorIO.PyOpenColorIO", "CDLTransform", "CreateFromFile", S, R(0, "src"), NONE, NONE, None),
    G("PyOpenColorIO.PyOpenColorIO", "CDLTransform", "CreateGroupFromFile", S, R(0, "src"), NONE, NONE, None),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "serialize", M, W(0, "fileName"), NONE, NONE, None),
    /* An archive packs every LUT of the configuration's search folders; a merge reads configurations by name from
     * its search path and working folder: what they read is found by the library, never named by the call. */
    G("PyOpenColorIO.PyOpenColorIO", "Config", "archive", M, NONE, NONE, NONE, RefuseColor),
    G("PyOpenColorIO.PyOpenColorIO", "ConfigMerger", "mergeConfigs", M, NONE, NONE, NONE, RefuseColor),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ConfigMergingHelpers.MergeConfigs", F, NONE, NONE, NONE, RefuseColor),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ConfigMergingHelpers.MergeColorSpace", F, NONE, NONE, NONE,
      RefuseColor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "instantiateDisplayFromICCProfile", M,
      R(0, "ICCProfileFilepath"), NONE, NONE, None),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ExtractOCIOZArchive", F, R(0, nullptr), W(1, nullptr), NONE, None),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "getProcessor", M, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "GetProcessorFromConfigs", S, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "GetProcessorFromBuiltinColorSpace", S, NONE, NONE, NONE,
      OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "GetProcessorToBuiltinColorSpace", S, NONE, NONE, NONE,
      OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "MixingColorSpaceManager", "__init__", I, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Baker", "bake", M, W(0, "fileName"), NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "GroupTransform", "write", M, W(1, "fileName"), NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "LegacyViewingPipeline", "getProcessor", M, NONE, NONE, NONE, OcioProcessor),
    /* The helpers are submodules (pybind11's def_submodule): their functions are gated by `Submodule.function`. */
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "DisplayViewHelpers.GetProcessor", F, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "DisplayViewHelpers.GetIdentityProcessor", F, NONE, NONE, NONE,
      OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "DisplayViewHelpers.AddDisplayView", F, NONE, NONE, NONE,
      RefuseUnchecked),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ColorSpaceHelpers.AddColorSpace", F, NONE, NONE, NONE, RefuseUnchecked),
    /* What changes the process for every later reader: OpenColorIO's own environment and hooks. */
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "SetEnvVariable", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "UnsetEnvVariable", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "SetComputeHashFunction", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ResetComputeHashFunction", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "SetLoggingFunction", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "ResetToDefaultLoggingFunction", F, NONE, NONE, NONE, RefuseProcess),
    G("PyOpenColorIO.PyOpenColorIO", nullptr, "SetLoggingLevel", F, NONE, NONE, NONE, RefuseProcess),
    /* A configuration a holder keeps and makes processors from later: given the judged copy. */
    G("PyOpenColorIO.PyOpenColorIO", "MixingColorSpaceManager", "refresh", M, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "ColorSpaceMenuParameters", "__init__", I, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "ColorSpaceMenuParameters", "setConfig", M, NONE, NONE, NONE, OcioProcessor),
    /* A script's own IO proxy reads whatever it chooses, natively too: never a confined configuration's. */
    G("PyOpenColorIO.PyOpenColorIO", "Config", "CreateFromConfigIOProxy", S, NONE, NONE, NONE, RefuseUnchecked),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "setConfigIOProxy", M, NONE, NONE, NONE, RefuseUnchecked),
    /* A search in a script's context's folders: whether a private file exists (an existence oracle). */
    G("PyOpenColorIO.PyOpenColorIO", "Context", "resolveFileLocation", M, NONE, NONE, NONE, RefuseUnchecked),
    /* These make processors of a configuration's own transforms too. */
    G("PyOpenColorIO.PyOpenColorIO", "Config", "isColorSpaceLinear", M, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "getCacheID", M, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "IdentifyBuiltinColorSpace", S, NONE, NONE, NONE, OcioProcessor),
    G("PyOpenColorIO.PyOpenColorIO", "Config", "IdentifyInterchangeSpace", S, NONE, NONE, NONE, OcioProcessor),

    /* OpenEXR. */
    G("OpenEXR", "File", "__init__", I, R(0, "filename"), NONE, NONE, None),
    G("OpenEXR", "File", "write", M, W(0, "filename"), NONE, NONE, None),
    G("OpenEXR", "InputFile", "__init__", I, R(0, nullptr), NONE, NONE, None),
    G("OpenEXR", "OutputFile", "__init__", I, W(0, nullptr), NONE, NONE, None),
    G("OpenEXR", "InputFile", "__new__", N, R(0, nullptr), NONE, NONE, None),
    G("OpenEXR", "OutputFile", "__new__", N, W(0, nullptr), NONE, NONE, None),
    G("OpenEXR", nullptr, "isOpenExrFile", F, R(0, nullptr), NONE, NONE, None),

    /* OpenTimelineIO: its adapters are Python (audited); the core's JSON files are native. */
    G("opentimelineio._otio", "SerializableObject", "to_json_file", M, W(0, "file_name"), NONE, NONE, None),
    G("opentimelineio._otio", "SerializableObject", "from_json_file", S, R(0, "file_name"), NONE, NONE, None),
    G("opentimelineio._otio", nullptr, "deserialize_json_from_file", F, R(0, "filename"), NONE, NONE, None),
    G("opentimelineio._otio", nullptr, "_serialize_json_to_file", F, W(1, "filename"), NONE, NONE, None),

    /* OSL queries: a shader name looked up in a search path. */
    G("oslquery.oslquery", "OSLQuery", "__init__", I, R(0, "shadername"), D(1, "searchpath"), NONE, SearchName),
    G("oslquery.oslquery", "OSLQuery", "open", M, R(0, "shadername"), D(1, "searchpath"), NONE, SearchName),

    /* Audaspace. */
    G("aud", "Sound", "__new__", N, R(0, "filename"), NONE, NONE, None),
    /* An output device opens a sound server, which can start one (JACK runs ~/.jackdrc's first line; PulseAudio
     * autospawns): a script plays sound through Blender's own device, never a device of its own. */
    G("aud", "Device", "__new__", N, NONE, NONE, NONE, RefuseProgram),
    G("aud", "Sound", "file", C, R(0, "filename"), NONE, NONE, None),
    G("aud", "Sound", "write", M, W(0, "filename"), NONE, NONE, None),
    G("aud", "HRTF", "loadLeftHrtfSet", M, D(1, "directory"), NONE, NONE, None),
    G("aud", "HRTF", "loadRightHrtfSet", M, D(1, "directory"), NONE, NONE, None),

    /* Mantaflow: arguments by name or position, signatures unpublished: every string is a path. */
    G("manta", nullptr, "save", F, AW, NONE, NONE, None),
    G("manta", nullptr, "load", F, AR, NONE, NONE, None),
    G("manta", nullptr, "getUniFileSize", F, AR, NONE, NONE, None),
    G("manta", nullptr, "getNpzFileSize", F, AR, NONE, NONE, None),
    G("manta", nullptr, "printUniFileInfoString", F, AR, NONE, NONE, None),
    G("manta", "*", "save", M, AW, NONE, NONE, None),
    G("manta", "*", "saveMean", M, AW, NONE, NONE, None),
    G("manta", "*", "load", M, AR, NONE, NONE, None),
    G("manta", "*", "readParticles", M, AR, NONE, NONE, None),
};

const size_t gate_count = sizeof(gates) / sizeof(gates[0]);

}  // namespace blender::angelo_guard
