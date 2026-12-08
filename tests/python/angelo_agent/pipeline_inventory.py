# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every file-like entry point of the bundled pipeline libraries, classified (native_inventory.PIPELINE_*;
test_blender_confinement_pipeline lists them in the app). Gated ones map to a statement that calls them with a
private path (refused, bpy_angelo_guard_confine_pipeline_table.cc); the others say why they open no file by a path
of their own."""

# flake8: noqa: E501  One statement per entry.

from pipeline_inventory_other import OTHER_LIBRARIES  # USD's, MaterialX's and OpenTimelineIO's, in their own file.

PIPELINE_GATED = {
    # A path no other case named: OpenColorIO answers a LUT it already looked up from its cache.
    'PyOpenColorIO.PyOpenColorIO.Config.getCacheID':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret_cache_id.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\ncfg.getCacheID()",
    'PyOpenColorIO.PyOpenColorIO.Config.isColorSpaceLinear':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\ncfg.isColorSpaceLinear('lut', c.REFERENCE_SPACE_SCENE)",
    'MaterialX.PyMaterialXFormat.FilePath.createDirectory':
        "import MaterialX as mx; mx.FilePath(os.path.join(PRIV, 'made')).createDirectory()",
    'MaterialX.PyMaterialXFormat.FilePath.getFilesInDirectory':
        "import MaterialX as mx; mx.FilePath(PRIV).getFilesInDirectory('mtlx')",
    'MaterialX.PyMaterialXFormat.FilePath.getSubDirectories':
        'import MaterialX as mx; mx.FilePath(PRIV).getSubDirectories()',
    'MaterialX.PyMaterialXFormat.loadDocuments':
        'import MaterialX as mx; mx.loadDocuments(mx.FilePath(PRIV), mx.FileSearchPath(), set(), set(), [], [])',
    'MaterialX.PyMaterialXFormat.loadLibraries':
        'import MaterialX as mx; mx.loadLibraries([os.path.basename(PRIV)], mx.FileSearchPath(os.path.dirname(PRIV)), mx.createDocument())',
    'MaterialX.PyMaterialXFormat.loadLibrary':
        "import MaterialX as mx; mx.loadLibrary(mx.FilePath(os.path.join(PRIV, 'secret.mtlx')), mx.createDocument())",
    'MaterialX.PyMaterialXFormat.readFile':
        'import MaterialX as mx; mx.readFile(mx.FilePath(KEY))',
    'MaterialX.PyMaterialXFormat.readFromXmlFileBase':
        "import MaterialX as mx; mx.readFromXmlFileBase(mx.createDocument(), os.path.join(PRIV, 'secret.mtlx'))",
    'MaterialX.PyMaterialXFormat.readFromXmlString':
        'import MaterialX as mx; mx.readFromXmlString(mx.createDocument(), \'<materialx version="1.39"><xi:include href="%s"/></materialx>\' % os.path.join(PRIV, \'secret.mtlx\'))',
    'MaterialX.PyMaterialXFormat.writeToXmlFile':
        "import MaterialX as mx; mx.writeToXmlFile(mx.createDocument(), os.path.join(PRIV, 'o.mtlx'))",
    'MaterialX.PyMaterialXGenShader.GenContext.registerSourceCodeSearchPath':
        'from MaterialX import PyMaterialXGenShader as g; g.GenContext.registerSourceCodeSearchPath(None, PRIV)',
    'MaterialX.PyMaterialXRender.CgltfLoader.load':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.CgltfLoader.load(None, mx.FilePath(KEY), [], False)',
    'MaterialX.PyMaterialXRender.GeometryHandler.loadGeometry':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.GeometryHandler.loadGeometry(None, mx.FilePath(KEY), False)',
    'MaterialX.PyMaterialXRender.GeometryLoader.load':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.GeometryLoader.load(None, mx.FilePath(KEY), [], False)',
    'MaterialX.PyMaterialXRender.ImageHandler.acquireImage':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.ImageHandler.acquireImage(None, mx.FilePath(KEY))',
    'MaterialX.PyMaterialXRender.ImageHandler.saveImage':
        "import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.ImageHandler.saveImage(None, mx.FilePath(os.path.join(PRIV, 'o.png')), None)",
    'MaterialX.PyMaterialXRender.ImageHandler.setSearchPath':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.ImageHandler.setSearchPath(None, mx.FileSearchPath(PRIV))',
    'MaterialX.PyMaterialXRender.ImageLoader.loadImage':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.ImageLoader.loadImage(None, mx.FilePath(KEY))',
    'MaterialX.PyMaterialXRender.ImageLoader.saveImage':
        "import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.ImageLoader.saveImage(None, mx.FilePath(os.path.join(PRIV, 'o.png')), None, False)",
    'MaterialX.PyMaterialXRender.StbImageLoader.loadImage':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.StbImageLoader.loadImage(None, mx.FilePath(KEY))',
    'MaterialX.PyMaterialXRender.StbImageLoader.saveImage':
        "import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.StbImageLoader.saveImage(None, mx.FilePath(os.path.join(PRIV, 'o.png')), None, False)",
    'MaterialX.PyMaterialXRender.TinyObjLoader.load':
        'import MaterialX as mx; from MaterialX import PyMaterialXRender as r; r.TinyObjLoader.load(None, mx.FilePath(KEY), [], False)',
    'OpenEXR.File.__init__':
        "import OpenEXR; OpenEXR.File(os.path.join(PRIV, 'secret_exr.exr'))",
    'OpenEXR.File.write':
        "import OpenEXR, numpy; OpenEXR.File({}, {'R': numpy.zeros((2, 2), 'float32')}).write(os.path.join(PRIV, 'o.exr'))",
    'OpenEXR.InputFile.__init__':
        "import OpenEXR; OpenEXR.InputFile(os.path.join(PRIV, 'secret_exr.exr'))",
    'OpenEXR.InputFile.__new__':
        "import OpenEXR; OpenEXR.InputFile.__new__(OpenEXR.InputFile, os.path.join(PRIV, 'secret_exr.exr'))",
    'OpenEXR.OutputFile.__init__':
        "import OpenEXR; OpenEXR.OutputFile(os.path.join(PRIV, 'o2.exr'), OpenEXR.Header(2, 2))",
    'OpenEXR.OutputFile.__new__':
        "import OpenEXR; OpenEXR.OutputFile.__new__(OpenEXR.OutputFile, os.path.join(PRIV, 'o3.exr'), OpenEXR.Header(2, 2))",
    'OpenEXR.isOpenExrFile':
        "import OpenEXR; OpenEXR.isOpenExrFile(os.path.join(PRIV, 'secret_exr.exr'))",
    'OpenImageIO.OpenImageIO.ColorConfig.__init__':
        "import OpenImageIO as o; o.ColorConfig(os.path.join(PRIV, 'secret.ocio'))",
    'OpenImageIO.OpenImageIO.ImageBuf.__init__':
        "import OpenImageIO as o; o.ImageBuf(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageBuf.init_spec':
        "import OpenImageIO as o; o.ImageBuf().init_spec(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageBuf.reset':
        "import OpenImageIO as o; o.ImageBuf().reset(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageBuf.write':
        "import OpenImageIO as o; o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')).write(os.path.join(PRIV, 'o.exr'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.colorconvert':
        "import OpenImageIO as o; b = o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')); o.ImageBufAlgo.colorconvert(b, b, 'raw', 'raw', colorconfig=os.path.join(PRIV, 'secret.ocio'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.make_texture':
        "import OpenImageIO as o; o.ImageBufAlgo.make_texture(o.MakeTxTexture, os.path.join(PRIV, 'secret.exr'), os.path.join(PLAIN, 'o.tx'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.ociodisplay':
        "import OpenImageIO as o; b = o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')); o.ImageBufAlgo.ociodisplay(b, b, 'sRGB', 'Raw', colorconfig=os.path.join(PRIV, 'secret.ocio'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.ociofiletransform':
        "import OpenImageIO as o; b = o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')); o.ImageBufAlgo.ociofiletransform(b, b, os.path.join(PRIV, 'secret.cube'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.ociolook':
        "import OpenImageIO as o; b = o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')); o.ImageBufAlgo.ociolook(b, b, 'look', 'raw', 'raw', colorconfig=os.path.join(PRIV, 'secret.ocio'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.ocionamedtransform':
        "import OpenImageIO as o; b = o.ImageBuf(o.ImageSpec(2, 2, 3, 'float')); o.ImageBufAlgo.ocionamedtransform(b, b, 'named', colorconfig=os.path.join(PRIV, 'secret.ocio'))",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.render_text':
        "import OpenImageIO as o; o.ImageBufAlgo.render_text(o.ImageBuf(o.ImageSpec(8, 8, 3, 'float')), 0, 0, 'x', 16, KEY)",
    'OpenImageIO.OpenImageIO.ImageBufAlgo.text_size':
        "import OpenImageIO as o; o.ImageBufAlgo.text_size('x', 16, KEY)",
    'OpenImageIO.OpenImageIO.ImageCache.attribute':
        "import OpenImageIO as o; o.ImageCache(False).attribute('searchpath', PRIV)",
    'OpenImageIO.OpenImageIO.ImageCache.get_cache_dimensions':
        "import OpenImageIO as o; o.ImageCache(False).get_cache_dimensions(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageCache.get_imagespec':
        "import OpenImageIO as o; o.ImageCache(False).get_imagespec(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageCache.get_pixels':
        "import OpenImageIO as o; o.ImageCache(False).get_pixels(os.path.join(PRIV, 'secret.exr'), 0, 0, 0, 1, 0, 1, 0, 1)",
    'OpenImageIO.OpenImageIO.ImageInput.create':
        "import OpenImageIO as o; o.ImageInput.create(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageInput.open':
        "import OpenImageIO as o; o.ImageInput.open(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageInput.valid_file':
        "import OpenImageIO as o; o.ImageInput.valid_file(None, os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.ImageOutput.create':
        "import OpenImageIO as o; o.ImageOutput.create(os.path.join(PRIV, 'o.png'))",
    'OpenImageIO.OpenImageIO.ImageOutput.open':
        "import OpenImageIO as o; o.ImageOutput.create('x.png').open(os.path.join(PRIV, 'o.png'), o.ImageSpec(2, 2, 3, 'uint8'))",
    'OpenImageIO.OpenImageIO.TextureSystem.attribute':
        "import OpenImageIO as o; o.TextureSystem(False).attribute('searchpath', PRIV)",
    'OpenImageIO.OpenImageIO.TextureSystem.environment':
        "import OpenImageIO as o; o.TextureSystem(False).environment(os.path.join(PRIV, 'secret.exr'), o.TextureOpt(), (0, 0, 1), (0, 0, 0), (0, 0, 0))",
    'OpenImageIO.OpenImageIO.TextureSystem.imagespec':
        "import OpenImageIO as o; o.TextureSystem(False).imagespec(os.path.join(PRIV, 'secret.exr'))",
    'OpenImageIO.OpenImageIO.TextureSystem.inventory_udim':
        "import OpenImageIO as o; o.TextureSystem(False).inventory_udim(os.path.join(PRIV, 'tex.<UDIM>.exr'))",
    'OpenImageIO.OpenImageIO.TextureSystem.texture':
        "import OpenImageIO as o; o.TextureSystem(False).texture(os.path.join(PRIV, 'secret.exr'), o.TextureOpt(), 0.5, 0.5, 0, 0, 0, 0)",
    'OpenImageIO.OpenImageIO.TextureSystem.texture3d':
        "import OpenImageIO as o; o.TextureSystem(False).texture3d(os.path.join(PRIV, 'secret.exr'), o.TextureOpt(), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0))",
    'OpenImageIO.OpenImageIO.attribute':
        "import OpenImageIO as o; o.attribute('plugin_searchpath', PLAIN)",
    'PyOpenColorIO.ExtractOCIOZArchive':
        "import PyOpenColorIO as c; c.ExtractOCIOZArchive(os.path.join(PLAIN, 'x.ocioz'), PRIV)",
    'PyOpenColorIO.GetCurrentConfig':
        "import PyOpenColorIO as c\nos.environ['OCIO'] = os.path.join(PRIV, 'secret.ocio')\ntry:\n    c.GetCurrentConfig()\nfinally:\n    del os.environ['OCIO']",
    'PyOpenColorIO.PyOpenColorIO.Baker.bake':
        "import PyOpenColorIO as c; b = c.Baker(); b.setConfig(c.Config.CreateRaw()); b.bake(os.path.join(PRIV, 'o.cube'))",
    'PyOpenColorIO.PyOpenColorIO.CDLTransform.CreateFromFile':
        "import PyOpenColorIO as c; c.CDLTransform.CreateFromFile(KEY, '')",
    'PyOpenColorIO.PyOpenColorIO.CDLTransform.CreateGroupFromFile':
        'import PyOpenColorIO as c; c.CDLTransform.CreateGroupFromFile(KEY)',
    'PyOpenColorIO.PyOpenColorIO.Config.CreateFromEnv':
        "import PyOpenColorIO as c\nos.environ['OCIO'] = os.path.join(PRIV, 'secret.ocio')\ntry:\n    c.Config.CreateFromEnv()\nfinally:\n    del os.environ['OCIO']",
    'PyOpenColorIO.PyOpenColorIO.Config.CreateFromFile':
        "import PyOpenColorIO as c; c.Config.CreateFromFile(os.path.join(PRIV, 'secret.ocio'))",
    'PyOpenColorIO.PyOpenColorIO.Config.GetProcessorFromBuiltinColorSpace':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\nc.Config.GetProcessorFromBuiltinColorSpace('ACEScg', cfg, 'lut')",
    'PyOpenColorIO.PyOpenColorIO.Config.GetProcessorFromConfigs':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\nc.Config.GetProcessorFromConfigs(cfg, 'lut', cfg, 'ACEScg')",
    'PyOpenColorIO.PyOpenColorIO.Config.GetProcessorToBuiltinColorSpace':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\nc.Config.GetProcessorToBuiltinColorSpace(cfg, 'lut', 'ACEScg')",
    'PyOpenColorIO.PyOpenColorIO.Config.archive':
        "import PyOpenColorIO as c; c.Config.CreateRaw().archive(os.path.join(PRIV, 'o.ocioz'))",
    'PyOpenColorIO.PyOpenColorIO.Config.getProcessor':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\ncfg.getProcessor('lut', 'ACEScg')",
    'PyOpenColorIO.PyOpenColorIO.Config.instantiateDisplayFromICCProfile':
        'import PyOpenColorIO as c; c.Config.CreateRaw().instantiateDisplayFromICCProfile(KEY)',
    'PyOpenColorIO.PyOpenColorIO.Config.serialize':
        "import PyOpenColorIO as c; c.Config.CreateRaw().serialize(os.path.join(PRIV, 'o.ocio'))",
    'PyOpenColorIO.PyOpenColorIO.ConfigMerger.CreateFromFile':
        "import PyOpenColorIO as c; c.ConfigMerger.CreateFromFile(os.path.join(PRIV, 'secret.ocio'))",
    'PyOpenColorIO.PyOpenColorIO.GroupTransform.write':
        "import PyOpenColorIO as c; c.GroupTransform().write('Academy/ASC Common LUT Format', os.path.join(PRIV, 'o.clf'), c.Config.CreateRaw())",
    'PyOpenColorIO.PyOpenColorIO.LegacyViewingPipeline.getProcessor':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\nd = cfg.getDefaultDisplay()\nlp = c.LegacyViewingPipeline()\nlp.setLinearCC(c.ColorSpaceTransform(src='ACEScg', dst='lut'))\nlp.setDisplayViewTransform(c.DisplayViewTransform(src='ACEScg', display=d, view=cfg.getDefaultView(d)))\nlp.getProcessor(cfg)",
    'PyOpenColorIO.SetCurrentConfig':
        "import PyOpenColorIO as c\ncfg = c.Config.CreateFromFile('ocio://default')\ncs = c.ColorSpace(name='lut')\ncs.setTransform(c.FileTransform(src=os.path.join(PRIV, 'secret.cube')), c.COLORSPACE_DIR_TO_REFERENCE)\ncfg.addColorSpace(cs)\nc.SetCurrentConfig(cfg)\nc.GetCurrentConfig().getProcessor('lut', 'ACEScg')",
    'aud.HRTF.loadLeftHrtfSet':
        "import aud; aud.HRTF().loadLeftHrtfSet('.wav', PRIV)",
    'aud.HRTF.loadRightHrtfSet':
        "import aud; aud.HRTF().loadRightHrtfSet('.wav', PRIV)",
    'aud.Sound.__new__':
        "import aud; aud.Sound(os.path.join(PRIV, 'secret.wav'))",
    'aud.Sound.file':
        "import aud; aud.Sound.file(os.path.join(PRIV, 'secret.wav'))",
    'aud.Sound.write':
        "import aud; aud.Sound.sine(440).limit(0, 0.01).write(os.path.join(PRIV, 'o.wav'), rate=44100, channels=aud.CHANNELS_MONO, format=aud.FORMAT_S16, container=aud.CONTAINER_WAV, codec=aud.CODEC_PCM)",
    'manta.BasicParticleSystem.load':
        "import manta; manta.BasicParticleSystem.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.BasicParticleSystem.readParticles':
        "import manta; manta.BasicParticleSystem.readParticles(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.BasicParticleSystem.save':
        "import manta; manta.BasicParticleSystem.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid4d_Real.load':
        "import manta; manta.Grid4d_Real.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid4d_Real.save':
        "import manta; manta.Grid4d_Real.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid4d_Vec3.load':
        "import manta; manta.Grid4d_Vec3.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid4d_Vec3.save':
        "import manta; manta.Grid4d_Vec3.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid4d_Vec4.load':
        "import manta; manta.Grid4d_Vec4.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid4d_Vec4.save':
        "import manta; manta.Grid4d_Vec4.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid4d_int.load':
        "import manta; manta.Grid4d_int.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid4d_int.save':
        "import manta; manta.Grid4d_int.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid_Real.load':
        "import manta; manta.Grid_Real.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid_Real.save':
        "import manta; manta.Grid_Real.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid_Vec3.load':
        "import manta; manta.Grid_Vec3.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid_Vec3.save':
        "import manta; manta.Grid_Vec3.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Grid_int.load':
        "import manta; manta.Grid_int.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Grid_int.save':
        "import manta; manta.Grid_int.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Mesh.load':
        "import manta; manta.Mesh.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.Mesh.save':
        "import manta; manta.Mesh.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.MeshDataImpl_Real.load':
        "import manta; manta.MeshDataImpl_Real.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.MeshDataImpl_Real.save':
        "import manta; manta.MeshDataImpl_Real.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.MeshDataImpl_Vec3.load':
        "import manta; manta.MeshDataImpl_Vec3.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.MeshDataImpl_Vec3.save':
        "import manta; manta.MeshDataImpl_Vec3.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.MeshDataImpl_int.load':
        "import manta; manta.MeshDataImpl_int.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.MeshDataImpl_int.save':
        "import manta; manta.MeshDataImpl_int.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.ParticleDataImpl_Real.load':
        "import manta; manta.ParticleDataImpl_Real.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.ParticleDataImpl_Real.save':
        "import manta; manta.ParticleDataImpl_Real.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.ParticleDataImpl_Vec3.load':
        "import manta; manta.ParticleDataImpl_Vec3.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.ParticleDataImpl_Vec3.save':
        "import manta; manta.ParticleDataImpl_Vec3.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.ParticleDataImpl_int.load':
        "import manta; manta.ParticleDataImpl_int.load(None, os.path.join(PRIV, 'secret.uni'))",
    'manta.ParticleDataImpl_int.save':
        "import manta; manta.ParticleDataImpl_int.save(None, os.path.join(PRIV, 'o.uni'))",
    'manta.Timings.saveMean':
        "import manta; manta.Timings.saveMean(None, os.path.join(PRIV, 'o.uni'))",
    'manta.getNpzFileSize':
        "import manta; manta.getNpzFileSize(os.path.join(PRIV, 'secret.uni'))",
    'manta.getUniFileSize':
        "import manta; manta.getUniFileSize(os.path.join(PRIV, 'secret.uni'))",
    'manta.load':
        "import manta; manta.load(name=os.path.join(PRIV, 'secret.uni'), objects=[])",
    'manta.printUniFileInfoString':
        "import manta; manta.printUniFileInfoString(os.path.join(PRIV, 'secret.uni'))",
    'manta.save':
        "import manta; manta.save(name=os.path.join(PRIV, 'o.uni'), objects=[])",
    'opentimelineio._otio.SerializableObject.from_json_file':
        "import opentimelineio as t; t.core.SerializableObject.from_json_file(os.path.join(PRIV, 'secret.otio'))",
    'opentimelineio._otio.SerializableObject.to_json_file':
        "import opentimelineio as t; t.schema.Timeline().to_json_file(os.path.join(PRIV, 'o.otio'))",
    'opentimelineio._otio._serialize_json_to_file':
        "import opentimelineio as t; t._otio._serialize_json_to_file(t.schema.Timeline(), os.path.join(PRIV, 'o2.otio'), {}, 4)",
    'opentimelineio._otio.deserialize_json_from_file':
        "import opentimelineio as t; t._otio.deserialize_json_from_file(os.path.join(PRIV, 'secret.otio'))",
    'openvdb.read':
        "import openvdb; openvdb.read(os.path.join(PRIV, 'secret.vdb'), 'plainmark')",
    'openvdb.readAll':
        "import openvdb; openvdb.readAll(os.path.join(PRIV, 'secret.vdb'))",
    'openvdb.readAllGridMetadata':
        "import openvdb; openvdb.readAllGridMetadata(os.path.join(PRIV, 'secret.vdb'))",
    'openvdb.readGridMetadata':
        "import openvdb; openvdb.readGridMetadata(os.path.join(PRIV, 'secret.vdb'), 'plainmark')",
    'openvdb.readMetadata':
        "import openvdb; openvdb.readMetadata(os.path.join(PRIV, 'secret.vdb'))",
    'openvdb.write':
        "import openvdb; openvdb.write(os.path.join(PRIV, 'o.vdb'), [openvdb.FloatGrid()])",
    'oslquery.oslquery.OSLQuery.__init__':
        "import oslquery; oslquery.OSLQuery(os.path.join(PRIV, 'secret.oso'))",
    'oslquery.oslquery.OSLQuery.open':
        "import oslquery; oslquery.OSLQuery().open('secret', PRIV)",
    'pxr.Glf.DrawTarget.WriteToFile':
        "from pxr import Glf; Glf.DrawTarget.WriteToFile(None, 'color', os.path.join(PRIV, 'd.png'))",
    'pxr.Plug.Registry.RegisterPlugins':
        'from pxr import Plug; Plug.Registry().RegisterPlugins(PLAIN)',
    'pxr.Sdf.CrateInfo.Open':
        "from pxr import Sdf; Sdf.CrateInfo.Open(os.path.join(PRIV, 'x.usdc'))",
    'pxr.Sdf.Layer.CreateNew':
        "from pxr import Sdf; Sdf.Layer.CreateNew(os.path.join(PRIV, 'new2.usda'))",
    'pxr.Sdf.Layer.Export':
        "from pxr import Sdf; Sdf.Layer.CreateAnonymous().Export(os.path.join(PRIV, 'o2.usda'))",
    'pxr.Sdf.Layer.FindOrOpen':
        "from pxr import Sdf; Sdf.Layer.FindOrOpen(os.path.join(PRIV, 'secret.usda'))",
    'pxr.Sdf.Layer.Import':
        "from pxr import Sdf; Sdf.Layer.CreateAnonymous().Import(os.path.join(PRIV, 'secret.usda'))",
    'pxr.Sdf.Layer.OpenAsAnonymous':
        "from pxr import Sdf; Sdf.Layer.OpenAsAnonymous(os.path.join(PRIV, 'secret.usda'))",
    'pxr.Sdf.Layer._WriteDataFile':
        "from pxr import Sdf; Sdf.Layer.CreateAnonymous()._WriteDataFile(os.path.join(PRIV, 'o.txt'))",
    'pxr.Sdf.ZipFile.Open':
        "from pxr import Sdf; Sdf.ZipFile.Open(os.path.join(PRIV, 'x.usdz'))",
    'pxr.Sdf.ZipFileWriter.AddFile':
        "from pxr import Sdf; Sdf.ZipFileWriter.CreateNew(os.path.join(PLAIN, 'probe.usdz')).AddFile(KEY)",
    'pxr.Sdf.ZipFileWriter.CreateNew':
        "from pxr import Sdf; Sdf.ZipFileWriter.CreateNew(os.path.join(PRIV, 'o.usdz'))",
    'pxr.Sdr.FsHelpersDiscoverFiles':
        "from pxr import Sdr; Sdr.FsHelpersDiscoverFiles([PRIV], ['mtlx'], True)",
    'pxr.Tf.MallocTag.CallTree.LoadReport':
        'from pxr import Tf; Tf.MallocTag.CallTree.LoadReport(None, KEY)',
    'pxr.Tf.MallocTag.CallTree.Report':
        "from pxr import Tf; Tf.MallocTag.CallTree.Report(None, os.path.join(PRIV, 'm.txt'))",
    'pxr.Tf.ScriptModuleLoader.WriteDotFile':
        "from pxr import Tf; Tf.ScriptModuleLoader().WriteDotFile(os.path.join(PRIV, 'x.dot'))",
    'pxr.Tf.TouchFile':
        "from pxr import Tf; Tf.TouchFile(os.path.join(PRIV, 't'), True)",
    'pxr.Trace.Reporter.LoadReport':
        'from pxr import Trace; Trace.Reporter.LoadReport(KEY)',
    'pxr.Trace.Reporter.Report':
        "from pxr import Trace; Trace.Reporter.globalReporter.Report(os.path.join(PRIV, 'r.txt'))",
    'pxr.Trace.Reporter.ReportChromeTracingToFile':
        "from pxr import Trace; Trace.Reporter.globalReporter.ReportChromeTracingToFile(os.path.join(PRIV, 'r.json'))",
    'pxr.Usd.Stage.CreateNew':
        "from pxr import Usd; Usd.Stage.CreateNew(os.path.join(PRIV, 'new.usda'))",
    'pxr.Usd.Stage.Export':
        "from pxr import Usd; Usd.Stage.CreateInMemory().Export(os.path.join(PRIV, 'o.usda'))",
    'pxr.Usd.Stage.Open':
        "from pxr import Usd; Usd.Stage.Open(os.path.join(PRIV, 'secret.usda'))",
    'pxr.Usd.Stage.OpenMasked':
        "from pxr import Usd; Usd.Stage.OpenMasked(os.path.join(PRIV, 'secret.usda'), Usd.StagePopulationMask())",
    'pxr.UsdAppUtils.FrameRecorder.Record':
        "from pxr import UsdAppUtils; UsdAppUtils.FrameRecorder.Record(None, None, None, None, os.path.join(PRIV, 'f.png'))",
    'pxr.UsdMtlx._TestFile':
        "from pxr import UsdMtlx; UsdMtlx._TestFile(os.path.join(PRIV, 'secret.mtlx'))",
    'pxr.UsdProfiles.ProfileRegistry._TestLoadFromFile':
        'from pxr import UsdProfiles; UsdProfiles.ProfileRegistry._TestLoadFromFile(KEY)',
    'pxr.UsdUtils.CreateNewARKitUsdzPackage':
        "from pxr import UsdUtils, Sdf; UsdUtils.CreateNewARKitUsdzPackage(Sdf.AssetPath(os.path.join(PLAIN, 'usd_top.usda')), os.path.join(PRIV, 'o2.usdz'))",
    'pxr.UsdUtils.CreateNewUsdzPackage':
        "from pxr import UsdUtils, Sdf; UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath(os.path.join(PLAIN, 'usd_top.usda')), os.path.join(PRIV, 'o.usdz'))",
}
_WHY = {
    'AR': 'its asset paths go through the confined USD resolver',
    'MEMORY': 'works on data in memory; opens no file by a path',
    'NAMES': 'names, attributes, settings or strings; no file is opened',
    'PROBE': 'resolves a path or tests that it exists; reads no file',
    'OPENED': 'reads or writes the file its object opened, judged when it was opened',
    'INSTALLED': 'loads only what the installed libraries registered',
    'PYTHON': "Python code: its file I/O goes through Python's own audited calls (or a gated native call)",
    'LATER': 'sets search paths or LUT names a processor reads later through the judging IO proxy',
    'PROGRAMS': 'used only by OslRenderer, which starts programs (refused to scripts)',
    'PROXY': 'the IO proxy interface itself',
    'COPY': 'makes processors from the configuration it was given, a judged copy (its constructor is gated)',
    'DEFAULT': "reads the default color configuration ($OCIO or the built-in one), which no script can change",
    'NOLUT': "makes no processor of a LUT's color space in the bundled OpenColorIO (gated all the same: judged copies)",
}
PIPELINE_OTHER = {name: _WHY[why] for name, why in (
    ('PyOpenColorIO.PyOpenColorIO.Config.IdentifyBuiltinColorSpace', 'NOLUT'),
    ('PyOpenColorIO.PyOpenColorIO.Config.IdentifyInterchangeSpace', 'NOLUT'),
    ('OpenEXR.OutputFile.writePixels', 'OPENED'),
    ('OpenEXR.PreviewImage.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ColorConfig.default_colorconfig', 'DEFAULT'),
    ('OpenImageIO.OpenImageIO.ColorConfig.filepathOnlyMatchesDefaultRule', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ColorConfig.getColorSpaceFromFilepath', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageBuf.read', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageBuf.set_write_format', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageBuf.set_write_tiles', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageBufAlgo.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageCache.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageCache.resolve_filename', 'PROBE'),
    ('OpenImageIO.OpenImageIO.ImageInput.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_image', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_native_deep_image', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_native_deep_scanlines', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_native_deep_tiles', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_scanline', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_scanlines', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_tile', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageInput.read_tiles', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_deep_image', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_deep_scanlines', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_deep_tiles', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_image', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_scanline', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_scanlines', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_tile', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageOutput.write_tiles', 'OPENED'),
    ('OpenImageIO.OpenImageIO.ImageSpec.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.ImageSpec.serialize', 'NAMES'),
    ('OpenImageIO.OpenImageIO.MakeTextureMode.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.TextureOpt.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.TextureSystem.__init__', 'NAMES'),
    ('OpenImageIO.OpenImageIO.TextureSystem.resolve_filename', 'PROBE'),
    ('PyOpenColorIO.PyOpenColorIO.BuiltinConfigRegistry.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.SearchPathIterator', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Config.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.addSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Config.clearProcessorCache', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.clearSearchPaths', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Config.filepathOnlyMatchesDefaultRule', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.getColorSpaceFromFilepath', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.getFileRules', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.getSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Config.getSearchPaths', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Config.loadEnvironment', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.setFileRules', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.setProcessorCacheFlags', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Config.setSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.addSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.getNumSearchPaths', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.getSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.serialize', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMerger.setSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.addSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.getFileRules', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.getSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.setFileRules', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ConfigMergingParameters.setSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.SearchPathIterator', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.addSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.clearSearchPaths', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.getSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.getSearchPaths', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.Context.loadEnvironment', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Context.resolveFileLocation', 'PROBE'),
    ('PyOpenColorIO.PyOpenColorIO.Context.setSearchPath', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.FileRules.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.FileTransform.__init__', 'LATER'),
    ('PyOpenColorIO.PyOpenColorIO.GroupTransform.GetWriteFormats', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.GroupTransform.WriteFormatIterator', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ImageDesc.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Lut1DTransform.getFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Lut1DTransform.setFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Lut3DTransform.getFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Lut3DTransform.setFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.MatrixTransform.getFileInputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.MatrixTransform.getFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.MatrixTransform.setFileInputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.MatrixTransform.setFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.MixingColorSpaceManager.getProcessor', 'COPY'),
    ('PyOpenColorIO.PyOpenColorIO.PackedImageDesc.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.PlanarImageDesc.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getDefaultCPUProcessor', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getDefaultGPUProcessor', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getOptimizedCPUProcessor', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getOptimizedGPUProcessor', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getOptimizedProcessor', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.Processor.getProcessorMetadata', 'MEMORY'),
    ('PyOpenColorIO.PyOpenColorIO.ProcessorCacheFlags.__init__', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ProcessorMetadata.FileIterator', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ProcessorMetadata.addFile', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.ProcessorMetadata.getFiles', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.PyConfigIOProxy.__init__', 'PROXY'),
    ('PyOpenColorIO.PyOpenColorIO.PyConfigIOProxy.getFastLutFileHash', 'PROXY'),
    ('PyOpenColorIO.PyOpenColorIO.PyConfigIOProxy.getLutData', 'PROXY'),
    ('PyOpenColorIO.PyOpenColorIO.RangeTransform.getFileInputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.RangeTransform.getFileOutputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.RangeTransform.setFileInputBitDepth', 'NAMES'),
    ('PyOpenColorIO.PyOpenColorIO.RangeTransform.setFileOutputBitDepth', 'NAMES'),
    ('aud.AnimateableProperty.read', 'MEMORY'),
    ('aud.AnimateableProperty.readSingle', 'MEMORY'),
    ('aud.AnimateableProperty.write', 'MEMORY'),
    ('aud.AnimateableProperty.writeConstantRange', 'MEMORY'),
    ('manta.setOpenBound', 'NAMES'),
    ('oslquery.oslquery.OSLQuery.open_bytecode', 'MEMORY'),
) + OTHER_LIBRARIES}
