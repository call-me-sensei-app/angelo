# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the colour libraries' audit (doc/angelo/script_confinement_pipeline.rst, "Every call classified").

Reads an enumeration of every callable the bundled PyOpenColorIO, OpenImageIO, OpenEXR and MaterialX extension
modules expose (made in the app by tests/python/angelo_agent/colour_enumeration.py: each callable's id and its
pybind11 signatures) and writes the ids a confined script may call without a judge:

* by rule: no parameter of any overload can carry a name, a path, a configuration, a context or code (only numbers,
  enums, buffers and the libraries' value types); an in-memory comparison, copy or container dunder, or pybind11's
  ABI conduit; a property's getter; or every text parameter is named from ``VALUE_NAMES``, the reviewed vocabulary
  of colour, display, view, look, role, channel and format names;
* by audit: ``AUDITED`` (each reviewed: it keeps a name in memory, or works on a file already opened and judged);
* never: ``REFUSED`` (each reviewed: it reads, lists or tests a file or folder it finds itself, or the environment),
  every callable of ``CLOSED_MODULES`` the rules don't allow, and every callable of ``UNREVIEWED_MODULES``.

What no table row judges and this file doesn't allow is refused while confined
(bpy_angelo_guard_confine_pipeline_unclassified.cc). Usage:
    python3 scripts/angelo/colour_audit.py scripts/addons_core/angelo_agent/assets/colour_audited.json MAC.json LINUX.json WIN.json

Every platform Angelo ships on is required (``PLATFORMS``): a signature's ``__doc__`` holds its default arguments,
which differ by platform (MaterialX's path list separator), so an audit without a platform's enumeration refuses that
platform's ordinary calls (build3 of 0428d9409b3 on Windows). test_native_colour_audit checks the file says so.
"""
import json
import re
import sys
from pathlib import Path

PLATFORMS = ("darwin", "linux", "win32")   # Where Angelo ships: each one's enumeration is required.
MODULES = ("PyOpenColorIO.PyOpenColorIO", "OpenImageIO.OpenImageIO", "OpenEXR", "MaterialX.Py")
# Text-like parameter types: they can carry a name, a path or code.
TEXTUAL = {"str", "bytes", "object", "?", "collections.abc.Buffer", "collections.abc.Sequence[str]",
           "collections.abc.Mapping[str, str]", "collections.abc.Set[str]", "tuple", "collections.abc.Iterable",
           "dict", "collections.abc.Callable", "typing.Any"}
FILE_TYPES = ("FilePath", "FileSearchPath", "ConfigIOProxy", "Config", "Context", "XmlReadOptions", "GenContext",
              "StringResolver")
# Objects that steer a later read the judges see only by name (a filename resolver, an image or geometry handler or
# loader, a library's options): a call that takes one names files too (review-ocio-judge-r4-6c9ecaaf7f6, MUST-1).
STEERING_SUFFIXES = ("Resolver", "Handler", "Loader", "Options")
# Path value types: their methods' ``self`` is the path (``FilePath.exists``: review-ocio-judge-r4, SHOULD-5).
PATH_TYPES = ("FilePath", "FileSearchPath")
IN_MEMORY_DUNDERS = {"__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__and__", "__or__", "__xor__",
                     "__getitem__", "__setitem__", "__delitem__", "__contains__", "__deepcopy__", "__copy__",
                     "__hash__", "__repr__", "__str__", "__iter__", "__next__", "__len__", "__bool__",
                     "_pybind11_conduit_v1_"}
VALUE_NAMES = set("""aliases alias algorithm alignx aligny appCategories attrName builtinColorSpaceName categories
category cccId channelnames channelorder channeltypes color color1 color2 colorSpace colorSpaceCategories
colorSpaceDescription colorSpaceFamily colorSpaceName colorSpacename color_space colorspace colorspaces
connectionColorSpaceName default_cs defaultval description dispName display displayColorSpaceName displayName
displays dstColorSpaceName dstDisplay dstInterchangeName dstView elementClass encoding encodingName encodings
equalityGroup errors family fillmode filtername format formatName fromspace functionName geomPropName id
inactiveColorSpaces input_color_space inputSpace interopID kernel layout look lookName looks message
mixingEncoding mixingSpace mode namedTransformName newchannelnames nodeName nodeType other_color_space outputName
pattern pixelName prefix processSpace regex replaceChar role roleName ruleName samplerName sep separator
shaperSpace sharedView srcColorSpaceName srcInterchangeName style targetSpace textcolor tonemapper tospace
typeName typeString type_hint uid userCategories view viewName views viewTransform viewTransformName
white_balance_mode workingSpaceName wrap mergedConfigDesc mergedConfigName verbose sthresh scontrast""".split())
# Modules whose text-taking calls are all refused: shader generation and rendering read source and image files from
# search paths a script can set, and start programs (OSL).
CLOSED_MODULES = ("MaterialX.PyMaterialXGen", "MaterialX.PyMaterialXRender")
# Not reviewed yet, so every call is refused: MaterialX's renderers draw through a context the confined script doesn't
# own (GLSL, Metal) or start a program (OSL's oslc and testrender, pipeline_inventory's OslRenderer). Whether a build's
# enumeration lists the GPU ones depends on the machine that made it (a GPU module imports only where its dependency
# loads), so none of them reaches the audit by rule alone.
UNREVIEWED_MODULES = ("MaterialX.PyMaterialXRenderGlsl", "MaterialX.PyMaterialXRenderMsl",
                      "MaterialX.PyMaterialXRenderOsl")
# Each platform's enumeration must hold every one of these modules' callables (an empty or partial one would leave
# that platform's digests out of the audit): its core libraries, present in every build.
CORE_MODULES = ("PyOpenColorIO.PyOpenColorIO", "OpenImageIO.OpenImageIO", "OpenEXR", "MaterialX.PyMaterialXCore",
                "MaterialX.PyMaterialXFormat")
# Reviewed: a name kept in memory, or work on a file already opened (and judged when it was opened).
AUDITED_PREFIXES = (
    "MaterialX.PyMaterialXCore:",   # The document model, in memory: files are read and written by Format's readers.
)
AUDITED = set("""
PyOpenColorIO.PyOpenColorIO:Config.setSearchPath PyOpenColorIO.PyOpenColorIO:Config.addSearchPath
PyOpenColorIO.PyOpenColorIO:Config.setWorkingDir PyOpenColorIO.PyOpenColorIO:Context.__init__
PyOpenColorIO.PyOpenColorIO:Context.setSearchPath PyOpenColorIO.PyOpenColorIO:Context.addSearchPath
PyOpenColorIO.PyOpenColorIO:Context.setWorkingDir PyOpenColorIO.PyOpenColorIO:Config.getColorSpaceFromFilepath
PyOpenColorIO.PyOpenColorIO:Config.filepathOnlyMatchesDefaultRule PyOpenColorIO.PyOpenColorIO:FileRules.setExtension
PyOpenColorIO.PyOpenColorIO:FileRules.insertRule PyOpenColorIO.PyOpenColorIO:GpuShaderDesc.CreateShaderDesc
PyOpenColorIO.PyOpenColorIO:GpuShaderDesc.addTexture PyOpenColorIO.PyOpenColorIO:GpuShaderDesc.add3DTexture
PyOpenColorIO.PyOpenColorIO:ProcessorMetadata.addFile PyOpenColorIO.PyOpenColorIO:ColorSpaceTransform.__init__
PyOpenColorIO.PyOpenColorIO:ColorSpaceTransform.setSrc PyOpenColorIO.PyOpenColorIO:ColorSpaceTransform.setDst
PyOpenColorIO.PyOpenColorIO:DisplayViewTransform.__init__ PyOpenColorIO.PyOpenColorIO:DisplayViewTransform.setSrc
PyOpenColorIO.PyOpenColorIO:FileTransform.__init__ PyOpenColorIO.PyOpenColorIO:FileTransform.setSrc
PyOpenColorIO.PyOpenColorIO:FileTransform.IsFormatExtensionSupported PyOpenColorIO.PyOpenColorIO:LookTransform.__init__
PyOpenColorIO.PyOpenColorIO:LookTransform.setSrc PyOpenColorIO.PyOpenColorIO:LookTransform.setDst
PyOpenColorIO.PyOpenColorIO:ConfigMergingParameters.setBaseConfigName
PyOpenColorIO.PyOpenColorIO:ConfigMergingParameters.setInputConfigName
PyOpenColorIO.PyOpenColorIO:ConfigMergingParameters.setSearchPath
PyOpenColorIO.PyOpenColorIO:ConfigMergingParameters.addSearchPath
PyOpenColorIO.PyOpenColorIO:ConfigMerger.setSearchPath PyOpenColorIO.PyOpenColorIO:ConfigMerger.addSearchPath
PyOpenColorIO.PyOpenColorIO:ConfigMerger.setWorkingDir
OpenImageIO.OpenImageIO:ColorConfig.getColorSpaceFromFilepath
OpenImageIO.OpenImageIO:ColorConfig.filepathOnlyMatchesDefaultRule
OpenImageIO.OpenImageIO:ImageCache.invalidate OpenImageIO.OpenImageIO:TextureSystem.invalidate
OpenImageIO.OpenImageIO:TextureSystem.close OpenImageIO.OpenImageIO:ImageBufAlgo.color_map
OpenEXR:InputFile.header OpenEXR:InputFile.channel OpenEXR:InputFile.channels OpenEXR:InputFile.close
OpenEXR:InputFile.isComplete OpenEXR:OutputFile.writePixels OpenEXR:OutputFile.currentScanLine OpenEXR:OutputFile.close
OpenEXR:Header OpenEXR:File.filename=set
MaterialX.PyMaterialXFormat:FilePath.__truediv__ MaterialX.PyMaterialXFormat:FileSearchPath.__init__
MaterialX.PyMaterialXFormat:FileSearchPath.append MaterialX.PyMaterialXFormat:FileSearchPath.prepend
MaterialX.PyMaterialXFormat:prependXInclude MaterialX.PyMaterialXFormat:XmlReadOptions.readXIncludeFunction=set
PyOpenColorIO.PyOpenColorIO:Baker.__init__ PyOpenColorIO.PyOpenColorIO:Baker.setConfig
PyOpenColorIO.PyOpenColorIO.DisplayViewHelpers:RemoveDisplayView
MaterialX.PyMaterialXFormat:FilePath.__init__ MaterialX.PyMaterialXFormat:FilePath.addExtension
MaterialX.PyMaterialXFormat:XmlReadOptions.parentXIncludes=set
MaterialX.PyMaterialXFormat:XmlWriteOptions.elementPredicate=set
MaterialX.PyMaterialXFormat:writeToXmlString
""".split()) | {   # A path's own text, worked on in memory: no file is looked at (its filesystem queries are rows).
    "MaterialX.PyMaterialXFormat:FilePath." + name for name in (
        "asString", "isEmpty", "isAbsolute", "getBaseName", "getParentPath", "getExtension", "removeExtension",
        "size", "getNormalized")} | {
    "MaterialX.PyMaterialXFormat:FileSearchPath." + name for name in ("asString", "clear", "size", "isEmpty")}
# Reviewed: it reads, lists or tests a file or folder it finds itself, or reads the environment; refused unless a
# table row judges it.
REFUSED = set("""
PyOpenColorIO.PyOpenColorIO:ResolveConfigPath PyOpenColorIO.PyOpenColorIO:GetEnvVariable
PyOpenColorIO.PyOpenColorIO:IsEnvVariablePresent PyOpenColorIO.PyOpenColorIO:Context.resolveStringVar
PyOpenColorIO.PyOpenColorIO:Config.loadEnvironment PyOpenColorIO.PyOpenColorIO:Context.loadEnvironment
PyOpenColorIO.PyOpenColorIO:Config.getCurrentContext
PyOpenColorIO.PyOpenColorIO:Config.instantiateDisplayFromMonitorName
OpenImageIO.OpenImageIO:ImageCache.resolve_filename OpenImageIO.OpenImageIO:TextureSystem.resolve_filename
OpenImageIO.OpenImageIO:TextureSystem.is_udim OpenImageIO.OpenImageIO:TextureSystem.resolve_udim
MaterialX.PyMaterialXFormat:FileSearchPath.find MaterialX.PyMaterialXFormat:flattenFilenames
MaterialX.PyMaterialXFormat:getSubdirectories MaterialX.PyMaterialXFormat:getEnvironmentPath
""".split())


def reviewed():
    """``colour_audit_reviewed.txt``: the reviewed text-taking callables (one id per line; ``#`` comments)."""
    from pathlib import Path
    lines = (Path(__file__).with_name("colour_audit_reviewed.txt").read_text(encoding="utf-8")).splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def _types(kind):
    """Each type a parameter's annotation names: a union's members, a generic's arguments, a C++ name's last part
    (``MaterialX_v1_39_4::GenContext``), each also as written."""
    parts = re.split(r"[|\[\],]", kind)
    found = {kind.strip()}
    for part in parts:
        part = part.strip()
        if part:
            found |= {part, re.split(r"::|\.", part)[-1]}
    return found


def _textual(kind):
    names = _types(kind or "?")
    return bool(names & TEXTUAL) or any(name in FILE_TYPES or name.endswith(STEERING_SUFFIXES) or "FilePath" in name
                                        or "Callable" in name for name in names)


def _file_type(kind):
    return any(name in FILE_TYPES or name.endswith(STEERING_SUFFIXES) for name in _types(kind or "?"))


# A closed module's call that takes a document or one of its elements works on the files it names (an image handler's
# getReferencedImages loads each image a document's inputs name: review-ocio-judge-r5-de37a26e743, SHOULD-2).
DOCUMENT_TYPES = ("Document", "Element")


def _risky(callable_):
    """Whether any overload takes a parameter (past ``self``, unless ``self`` is a path) that can carry a name, a
    path, a configuration, an object that steers a read, or code, and whether every such parameter is named from
    ``VALUE_NAMES``."""
    owner = callable_["id"].split(":", 1)[1].rsplit(".", 1)[0]
    method = callable_["kind"] in ("method", "init", "property_set", "property_get")
    skip = 1 if method and owner.rsplit(".", 1)[-1] not in PATH_TYPES else 0
    textual, all_values = False, True
    for overload in callable_.get("overloads") or [{"params": None}]:
        params = overload.get("params")
        if params is None:
            return True, False   # A signature the enumeration could not read: never allowed by rule.
        for param in params[skip:]:
            kind = param.get("type") or "?"
            if callable_["module"].startswith(CLOSED_MODULES) and _types(kind) & set(DOCUMENT_TYPES):
                return True, False   # Names files through what it reads of a document: never allowed by rule.
            if _textual(kind):
                textual = True
                all_values = all_values and param.get("name") in VALUE_NAMES and not _file_type(kind)
    return textual, textual and all_values


def table_rows(path):
    """The ids the table judges (``pipeline_table.cc``): ``(module, owner, name)``, owner ``None`` or ``"*"``."""
    rows = set()
    for match in re.finditer(r'G\("([^"]+)",\s*(nullptr|"[^"]*"),\s*"([^"]+)"', Path(path).read_text(encoding="utf-8")):
        module, owner, name = match.group(1), match.group(2), match.group(3)
        rows.add((module, None if owner == "nullptr" else owner.strip('"'), name))
    return rows


def _row(ident, module, rows):
    head, _, tail = ident.partition(":")
    for row_module, owner, name in rows:
        if owner is None and "%s:%s" % (row_module, name) == ident:
            return True
        if owner is None and "." in name and "%s.%s:%s" % (row_module, *name.rsplit(".", 1)) == ident:
            return True
        if owner is not None and row_module == module and (tail == "%s.%s" % (owner, name) or (
                owner == "*" and tail.rsplit(".", 1)[-1] == name)):
            return True
    return False


def audit(enumeration, rows=frozenset()):
    allowed, refused, counts = [], [], {}
    listed = AUDITED | reviewed()
    for callable_ in enumeration["callables"]:
        ident, module = callable_["id"], callable_["module"]
        if not module.startswith(MODULES):
            continue
        if _row(ident, module, rows):
            counts["table row"] = counts.get("table row", 0) + 1   # Judged by its row; never allowed here.
            refused.append(ident)
            continue
        tail = ident.split(":", 1)[1].rsplit(".", 1)[-1]
        textual, by_names = _risky(callable_)
        if ident in REFUSED:
            why = "refused"
        elif module.startswith(UNREVIEWED_MODULES):
            why = "unreviewed module"
        elif ident in listed:
            why = "audited"
        elif callable_["kind"] == "property_get" or not textual:
            why = "rule: nothing to name"
        elif tail in IN_MEMORY_DUNDERS:
            why = "rule: in-memory dunder"
        elif module.startswith(CLOSED_MODULES):
            why = "closed module"
        elif by_names:
            why = "rule: value names"
        elif ident.startswith(AUDITED_PREFIXES):
            why = "audited module"
        else:
            why = "unclassified"
        counts[why] = counts.get(why, 0) + 1
        (allowed if why.startswith(("rule", "audited")) else refused).append(ident)
    return sorted(set(allowed)), sorted(set(refused)), counts


def merge(enumerations):
    """One enumeration of every platform's: an id's overloads from all of them (risky on any is risky), and each
    digest any had; each module's version, which must agree."""
    merged, versions, platforms = {}, {}, {}
    for enumeration in enumerations:
        platform = enumeration.get("platform")
        if platform in platforms:
            raise SystemExit("two enumerations from %s: one per platform" % platform)
        if not enumeration.get("versions"):
            raise SystemExit("the %s enumeration names no module versions" % platform)
        held = {module: sum(1 for callable_ in enumeration["callables"] if callable_["module"] == module)
                for module in CORE_MODULES}
        if not all(held.values()):
            raise SystemExit("the %s enumeration holds none of %s" % (platform, ", ".join(
                module for module, count in held.items() if not count)))
        platforms[platform] = len(enumeration["callables"])
        for module, version in enumeration["versions"].items():
            if versions.setdefault(module, version) != version:
                raise SystemExit("%s is %s on one platform and %s on another" % (module, versions[module], version))
        for callable_ in enumeration["callables"]:
            entry = merged.setdefault(callable_["id"], dict(callable_, overloads=[], digests=set()))
            entry["overloads"] += callable_["overloads"]
            entry["digests"].add(callable_["digest"])
    missing = sorted(set(PLATFORMS) - set(platforms))
    if missing:
        raise SystemExit("no enumeration from %s: every platform Angelo ships on is required" % ", ".join(missing))
    return {"versions": versions, "platforms": sorted(platforms), "platform_callables": platforms,
            "callables": list(merged.values())}


def main():
    """``colour_audit.py OUT.json ENUMERATION.json...`` (one per platform)."""
    enumeration = merge([json.load(open(path, encoding="utf-8")) for path in sys.argv[2:]])
    rows = table_rows(Path(__file__).resolve().parents[2] / "source/blender/python/intern/"
                      "bpy_angelo_guard_confine_pipeline_table.cc")
    allowed, refused, counts = audit(enumeration, rows)
    digests = {callable_["id"]: sorted(callable_["digests"]) for callable_ in enumeration["callables"]}
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump({"about": "Colour library callables a confined script may call without a judge, each with the "
                            "signature digests it was reviewed with, for these module versions (built by "
                            "scripts/angelo/colour_audit.py from tests/python/angelo_agent/colour_enumeration.py; "
                            "anything else no table row judges is refused).",
                   "versions": enumeration["versions"], "platforms": enumeration["platforms"],
                   "platform_callables": enumeration["platform_callables"],
                   "allowed": {ident: digests[ident] for ident in allowed}}, handle, indent=0, sort_keys=True)
        handle.write("\n")
    print(json.dumps(counts, sort_keys=True), "allowed", len(allowed), "refused or judged", len(refused))


if __name__ == "__main__":
    main()
