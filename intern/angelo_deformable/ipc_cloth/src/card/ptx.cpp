// SPDX-License-Identifier: MIT OR Apache-2.0
// Compiles kernels while the library is built. Whoever runs it needs only the driver.
// ptx LIBNVRTC FOLDER OUT.cpp cloth|hair KIND...: as PTX for all cards. Their machine code is there for these kinds.
// ptx LIBNVRTC FOLDER OUT.cpp cloth|hair sm_KIND: that machine code for one kind.
// ptx LIBNVRTC FOLDER OUT.cpp cloth -DASKED: as PTX alone, with that option.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>
#ifdef _WIN32
#include <windows.h>
void *dlsym(HMODULE lib, const char *name) { return (void *)GetProcAddress(lib, name); }
static std::wstring to_wide(const std::string &utf8) {
  if (utf8.empty())
    return {};
  int n = MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), -1, nullptr, 0);
  if (n <= 0)
    return {};
  std::wstring out(static_cast<size_t>(n), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), -1, out.data(), n);
  if (!out.empty() && out.back() == L'\0')
    out.pop_back();
  return out;
}
HMODULE opened(std::string path) {
  for (auto &c : path)
    c = c == '/' ? '\\' : c;
  std::wstring wpath = to_wide(path);
  auto sep = wpath.rfind(L'\\');
  if (sep != std::wstring::npos)
    SetDllDirectoryW(wpath.substr(0, sep).c_str()); // it asks for a second file by its bare name
  return LoadLibraryW(wpath.c_str());
}
#else
#include <dlfcn.h>
void *opened(const std::string &path) { return dlopen(path.c_str(), RTLD_NOW); }
#endif

int main(int argc, char **argv) {
  if (argc < 5)
    return 2;
  auto lib = opened(argv[1]);
  if (!lib)
    return fprintf(stderr, "%s can't be loaded\n", argv[1]), 1;
  auto text = [&](const char *name) {
    std::ifstream in(std::string(argv[2]) + "/" + name);
    std::string s(std::istreambuf_iterator<char>(in), {});
    if (s.empty())
      fprintf(stderr, "no %s\n", name), exit(1);
    return s;
  };
  auto req = [&](const char *sym) {
    void *fn = dlsym(lib, sym);
    if (!fn)
      fprintf(stderr, "missing NVRTC symbol: %s\n", sym), exit(1);
    return fn;
  };
  auto create = (int (*)(void **, const char *, const char *, int, const char *const *, const char *const *))req("nvrtcCreateProgram");
  auto compile = (int (*)(void *, int, const char *const *))req("nvrtcCompileProgram");
  auto log = (int (*)(void *, char *))req("nvrtcGetProgramLog");
  auto size = [&](const char *name, void *program) {
    size_t m = 0;
    if (((int (*)(void *, size_t *))req(name))(program, &m) || !m)
      fprintf(stderr, "%s: nothing\n", name), exit(1);
    return m;
  };
  const std::string what = argv[4], last = argc > 5 ? argv[argc - 1] : "";
  const bool hair = what == "hair", code = !last.rfind("sm_", 0), asked = !last.rfind("-D", 0);
  const char *name[] = {hair ? "strand.h" : "layout.h", hair ? "stages.h" : "step.inc"}, *main = hair ? "hair.cu" : "kernels.cu";
  const int registers = hair ? 128 : 64;
  std::string source = text(main), first = text(name[0]), second = text(name[1]);
  const char *body[] = {first.c_str(), second.c_str()};
  // PTX is for Turing and later. How many registers that gets is told to the driver, see Making.
  std::string arch = "-arch=" + (code ? last : "compute_75"), room = "-maxrregcount=" + std::to_string(registers);
  std::vector<const char *> option = {arch.c_str(), "-std=c++17", "-prec-div=false", "-prec-sqrt=false", "-fmad=true"};
  if (code)
    option.push_back(room.c_str());
  if (asked)
    option.push_back(last.c_str());
  void *program = nullptr;
  if (create(&program, source.c_str(), main, 2, body, name))
    return 1;
  int bad = compile(program, option.size(), option.data());
  std::vector<char> q(size("nvrtcGetProgramLogSize", program) + 1);
  log(program, q.data()), fputs(q.data(), stderr);
  if (bad)
    return 1;
  std::ofstream out(argv[3]);
  out << "// Made from " << main << " by ptx.cpp.\n";
  if (code) {
    q.assign((size("nvrtcGetCUBINSize", program) + 7) / 8 * 8, 0), ((int (*)(void *, char *))req("nvrtcGetCUBIN"))(program, q.data());
    const std::string symbol = what + "_" + last.substr(3);
    out << "extern const unsigned long long " << symbol << "[];\nconst unsigned long long " << symbol << "[] = {" << std::hex; // whole words: a compiler reads them eight times as fast as bytes
    for (size_t i = 0; i < q.size(); i += 8) {
      unsigned long long k;
      memcpy(&k, &q[i], 8), out << (i % 128 ? "" : "\n") << "0x" << k << ',';
    }
    out << "};\n";
    return out.good() ? 0 : 1;
  }
  q.assign(size("nvrtcGetPTXSize", program) + 1, 0), ((int (*)(void *, char *))req("nvrtcGetPTX"))(program, q.data());
  out << "#include \"cuda.h\"\n";
  if (!hair) {
    int major = 0, minor = 0;
    ((int (*)(int *, int *))req("nvrtcVersion"))(&major, &minor);
    out << "const int cloth_cuda = " << 1000 * major + 10 * minor << ";\n";
  }
  std::string list;
  for (int i = 5; i < argc && !asked; i++) {
    out << "extern const unsigned long long " << what << "_" << argv[i] << "[];\n";
    list += std::string("{") + argv[i] + ", " + what + "_" + argv[i] + "}, ";
  }
  out << "static const char text[] = {";
  for (size_t i = 0; q[i]; i++)
    out << (i % 32 ? "" : "\n") << int(q[i]) << ',';
  out << "0};\nconst CardKernels " << what << "_kernels = {text, " << registers << ", {" << list << "{0, nullptr}}};\n";
  return out.good() ? 0 : 1;
}
