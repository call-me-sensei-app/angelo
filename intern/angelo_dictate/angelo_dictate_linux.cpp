// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Angelo on-device Linux offline voice dictation helper (`Helpers/angelo_dictate`).
// Zero hard DT_NEEDED dependencies on audio or ASR libraries (GLIBC <= 2.28 safe):
//   - Audio capture: runtime dlopen `libpulse-simple.so.0` (PulseAudio/PipeWire) with ALSA `libasound.so.2` fallback
//   - Offline ASR: runtime dlopen `libvosk.so` (streaming partial + final) or `libwhisper.so`
//   - Model lookup: $ANGELO_DICTATE_MODEL -> $ANGELO_STATE_DIR/dictation-models/ -> ~/.local/share/angelo/dictation-models/

#include "angelo_dictate_common.hh"

#if defined(__linux__)

#include <csignal>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <sys/stat.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <string>
#include <vector>

namespace {

std::atomic<bool> g_stop{false};

void on_signal(int) {
  g_stop.store(true);
}

bool path_exists(const std::string &p) {
  struct stat st {};
  return !p.empty() && stat(p.c_str(), &st) == 0;
}

std::string default_linux_locale() {
  const char *env = std::getenv("LC_ALL");
  if (!env || !env[0]) env = std::getenv("LANG");
  if (!env || !env[0]) return "en-US";
  std::string loc(env);
  auto dot = loc.find('.');
  if (dot != std::string::npos) loc.resize(dot);
  for (char &c : loc) {
    if (c == '_') c = '-';
  }
  return loc.empty() ? "en-US" : loc;
}

std::string find_dictation_model(const std::string &locale) {
  if (const char *env = std::getenv("ANGELO_DICTATE_MODEL"); env && path_exists(env)) {
    return std::string(env);
  }
  std::vector<std::string> roots;
  if (const char *st = std::getenv("ANGELO_STATE_DIR"); st && st[0]) {
    roots.push_back(std::string(st) + "/dictation-models");
  }
  if (const char *home = std::getenv("HOME"); home && home[0]) {
    roots.push_back(std::string(home) + "/.local/share/angelo/dictation-models");
    roots.push_back(std::string(home) + "/.config/angelo/dictation-models");
  }
  roots.push_back("/usr/share/angelo/dictation-models");

  std::string short_lang = locale.substr(0, locale.find('-'));
  for (const auto &root : roots) {
    if (!path_exists(root)) continue;
    for (const std::string &cand : {
             root + "/" + locale,
             root + "/" + short_lang,
             root + "/vosk-model-small-" + short_lang,
             root + "/default",
         }) {
      if (path_exists(cand)) {
        return cand;
      }
    }
  }
  return "";
}

// Minimal PulseAudio Simple API structs & function typedefs (loaded via dlopen).
struct pa_sample_spec {
  int format;     // PA_SAMPLE_S16LE == 3
  uint32_t rate;  // 16000 Hz
  uint8_t channels;
};

using fn_pa_simple_new = void *(*)(const char *, const char *, int, const char *, const char *,
                                   const pa_sample_spec *, const void *, const void *, int *);
using fn_pa_simple_read = int (*)(void *, void *, size_t, int *);
using fn_pa_simple_free = void (*)(void *);

struct AudioInput {
  void *dl_pa = nullptr;
  void *pa_handle = nullptr;
  fn_pa_simple_read pa_read = nullptr;
  fn_pa_simple_free pa_free = nullptr;

  void *dl_alsa = nullptr;
  void *alsa_pcm = nullptr;
  long (*alsa_readi)(void *, void *, unsigned long) = nullptr;
  int (*alsa_prepare)(void *) = nullptr;
  int (*alsa_close)(void *) = nullptr;

  bool open_mic() {
    // 1. Try PulseAudio / PipeWire pulse-simple first (works seamlessly on desktop Wayland/X11).
    dl_pa = dlopen("libpulse-simple.so.0", RTLD_LAZY);
    if (dl_pa) {
      auto pa_new = reinterpret_cast<fn_pa_simple_new>(dlsym(dl_pa, "pa_simple_new"));
      pa_read = reinterpret_cast<fn_pa_simple_read>(dlsym(dl_pa, "pa_simple_read"));
      pa_free = reinterpret_cast<fn_pa_simple_free>(dlsym(dl_pa, "pa_simple_free"));
      if (pa_new && pa_read && pa_free) {
        pa_sample_spec ss{};
        ss.format = 3;  // PA_SAMPLE_S16LE
        ss.rate = 16000;
        ss.channels = 1;
        int err = 0;
        pa_handle = pa_new(nullptr, "Angelo Dictate", 2 /*PA_STREAM_RECORD*/, nullptr, "dictation",
                           &ss, nullptr, nullptr, &err);
        if (pa_handle) {
          return true;
        }
      }
    }
    // 2. Fallback to ALSA (libasound.so.2) direct capture.
    dl_alsa = dlopen("libasound.so.2", RTLD_LAZY);
    if (dl_alsa) {
      using fn_open = int (*)(void **, const char *, int, int);
      using fn_set_params = int (*)(void *, int, int, unsigned int, unsigned int, int, unsigned int);
      auto pcm_open = reinterpret_cast<fn_open>(dlsym(dl_alsa, "snd_pcm_open"));
      auto pcm_set = reinterpret_cast<fn_set_params>(dlsym(dl_alsa, "snd_pcm_set_params"));
      alsa_readi = reinterpret_cast<long (*)(void *, void *, unsigned long)>(dlsym(dl_alsa, "snd_pcm_readi"));
      alsa_prepare = reinterpret_cast<int (*)(void *)>(dlsym(dl_alsa, "snd_pcm_prepare"));
      alsa_close = reinterpret_cast<int (*)(void *)>(dlsym(dl_alsa, "snd_pcm_close"));
      if (pcm_open && pcm_set && alsa_readi && alsa_close) {
        if (pcm_open(&alsa_pcm, "default", 1 /*SND_PCM_STREAM_CAPTURE*/, 0) == 0) {
          // Format 2 = SND_PCM_FORMAT_S16_LE, Access 3 = SND_PCM_ACCESS_RW_INTERLEAVED.
          if (pcm_set(alsa_pcm, 2, 3, 1, 16000, 1, 100000) == 0) {
            return true;
          }
          alsa_close(alsa_pcm);
          alsa_pcm = nullptr;
        }
      }
    }
    return false;
  }

  ssize_t read_chunk(int16_t *buf, size_t samples) {
    if (pa_handle && pa_read) {
      int err = 0;
      return pa_read(pa_handle, buf, samples * sizeof(int16_t), &err) >= 0 ? static_cast<ssize_t>(samples) : -1;
    }
    if (alsa_pcm && alsa_readi) {
      long got = alsa_readi(alsa_pcm, buf, static_cast<unsigned long>(samples));
      if (got == -32 /* -EPIPE overrun */ && alsa_prepare && alsa_prepare(alsa_pcm) == 0) {
        got = alsa_readi(alsa_pcm, buf, static_cast<unsigned long>(samples));
      }
      return static_cast<ssize_t>(got);
    }
    return -1;
  }

  void close() {
    if (pa_handle && pa_free) {
      pa_free(pa_handle);
      pa_handle = nullptr;
    }
    if (dl_pa) {
      dlclose(dl_pa);
      dl_pa = nullptr;
    }
    if (alsa_pcm && alsa_close) {
      alsa_close(alsa_pcm);
      alsa_pcm = nullptr;
    }
    if (dl_alsa) {
      dlclose(dl_alsa);
      dl_alsa = nullptr;
    }
  }

  ~AudioInput() { close(); }
};

bool probe_audio_libs() {
  if (void *h = dlopen("libpulse-simple.so.0", RTLD_LAZY)) {
    dlclose(h);
    return true;
  }
  if (void *h = dlopen("libasound.so.2", RTLD_LAZY)) {
    dlclose(h);
    return true;
  }
  return false;
}

// Runtime dlopen Vosk offline streaming ASR (`libvosk.so` next to helper or on library search path).
struct VoskEngine {
  void *dl = nullptr;
  void *(*model_new)(const char *) = nullptr;
  void (*model_free)(void *) = nullptr;
  void *(*rec_new)(void *, float) = nullptr;
  void (*rec_free)(void *) = nullptr;
  int (*accept_waveform)(void *, const char *, int) = nullptr;
  const char *(*result)(void *) = nullptr;
  const char *(*partial_result)(void *) = nullptr;
  const char *(*final_result)(void *) = nullptr;
  void (*set_log_level)(int) = nullptr;

  bool load() {
    for (const char *cand : {"libvosk.so", "libvosk.so.0"}) {
      dl = dlopen(cand, RTLD_LAZY);
      if (dl) break;
    }
    if (!dl) return false;
    model_new = reinterpret_cast<void *(*)(const char *)>(dlsym(dl, "vosk_model_new"));
    model_free = reinterpret_cast<void (*)(void *)>(dlsym(dl, "vosk_model_free"));
    rec_new = reinterpret_cast<void *(*)(void *, float)>(dlsym(dl, "vosk_recognizer_new"));
    rec_free = reinterpret_cast<void (*)(void *)>(dlsym(dl, "vosk_recognizer_free"));
    accept_waveform = reinterpret_cast<int (*)(void *, const char *, int)>(dlsym(dl, "vosk_recognizer_accept_waveform"));
    result = reinterpret_cast<const char *(*)(void *)>(dlsym(dl, "vosk_recognizer_result"));
    partial_result = reinterpret_cast<const char *(*)(void *)>(dlsym(dl, "vosk_recognizer_partial_result"));
    final_result = reinterpret_cast<const char *(*)(void *)>(dlsym(dl, "vosk_recognizer_final_result"));
    set_log_level = reinterpret_cast<void (*)(int)>(dlsym(dl, "vosk_set_log_level"));
    return model_new && model_free && rec_new && rec_free && accept_waveform && result && partial_result && final_result;
  }

  ~VoskEngine() {
    if (dl) dlclose(dl);
  }
};

// Extract string value for `"text"` or `"partial"` from Vosk's compact JSON response.
std::string extract_json_field(const char *raw, const char *key) {
  if (!raw) return "";
  std::string s(raw);
  std::string needle = std::string("\"") + key + "\"";
  auto pos = s.find(needle);
  if (pos == std::string::npos) return "";
  pos = s.find(':', pos + needle.size());
  if (pos == std::string::npos) return "";
  pos = s.find('"', pos + 1);
  if (pos == std::string::npos) return "";
  ++pos;
  std::string out;
  while (pos < s.size() && s[pos] != '"') {
    if (s[pos] == '\\' && pos + 1 < s.size()) {
      ++pos;
    }
    out.push_back(s[pos++]);
  }
  return out;
}

}  // namespace

int main(int argc, char **argv) {
  using namespace angelo_dictate;
  Config cfg = parse_args(argc, argv);
  if (cfg.show_version) {
    std::printf("angelo_dictate %s\n", kHelperVersion);
    std::fflush(stdout);
    return 0;
  }

  const std::string eff_locale = cfg.locale.empty() ? default_linux_locale() : cfg.locale;
  const std::string model_path = find_dictation_model(eff_locale);
  const bool audio_ok = probe_audio_libs();
  VoskEngine vosk;
  const bool asr_ok = vosk.load();
  const bool available = audio_ok && asr_ok && !model_path.empty();

  if (cfg.probe_only) {
    std::string detail;
    if (!audio_ok) {
      detail = "PulseAudio (libpulse-simple.so.0) or ALSA (libasound.so.2) not found.";
    } else if (!asr_ok) {
      detail = "Offline ASR runtime (libvosk.so) not installed.";
    } else if (model_path.empty()) {
      detail = "model_missing: install a local dictation model under ~/.local/share/angelo/dictation-models/.";
    }
    emit_probe("linux", "linux_offline_vosk", eff_locale, available, true, true, "authorized", model_path, detail);
    return 0;
  }

  if (!available) {
    emit_error(model_path.empty() ? "model_missing" : "unavailable",
               model_path.empty()
                   ? "No offline Linux speech model installed in ~/.local/share/angelo/dictation-models/."
                   : "Linux offline dictation audio or ASR runtime is unavailable.");
    return 1;
  }

  std::signal(SIGINT, on_signal);
  std::signal(SIGTERM, on_signal);

  if (vosk.set_log_level) {
    vosk.set_log_level(-1);
  }
  void *model = vosk.model_new(model_path.c_str());
  if (!model) {
    emit_error("model_load_failed", "Failed to load offline Linux speech model.");
    return 1;
  }
  void *rec = vosk.rec_new(model, 16000.0f);
  if (!rec) {
    vosk.model_free(model);
    emit_error("recognizer_init_failed", "Failed to initialize offline Linux speech recognizer.");
    return 1;
  }

  AudioInput audio;
  if (!audio.open_mic()) {
    vosk.rec_free(rec);
    vosk.model_free(model);
    emit_error("audio_input_failed", "Failed to open Linux microphone (PulseAudio/PipeWire/ALSA).");
    return 1;
  }

  emit_ready(eff_locale, true, "linux_offline_vosk");
  std::vector<int16_t> chunk(1600);  // 100 ms @ 16 kHz mono
  std::string accumulated;
  std::string last_partial;
  std::string last_emitted;
  auto start_t = std::chrono::steady_clock::now();
  auto last_speech_t = start_t;
  bool heard_speech = false;

  while (!g_stop.load()) {
    auto now = std::chrono::steady_clock::now();
    if (std::chrono::duration_cast<std::chrono::seconds>(now - start_t).count() >= cfg.max_seconds) {
      break;
    }
    if (heard_speech &&
        std::chrono::duration_cast<std::chrono::milliseconds>(now - last_speech_t).count() >= 2000) {
      break;
    }
    ssize_t got = audio.read_chunk(chunk.data(), chunk.size());
    if (got < 0) {
      break;
    }
    if (got == 0) {
      continue;
    }
    int is_final = vosk.accept_waveform(
        rec, reinterpret_cast<const char *>(chunk.data()), static_cast<int>(static_cast<size_t>(got) * sizeof(int16_t)));
    if (is_final > 0) {
      std::string seg = extract_json_field(vosk.result(rec), "text");
      if (!seg.empty()) {
        if (!accumulated.empty()) accumulated += " ";
        accumulated += seg;
        heard_speech = true;
        last_speech_t = std::chrono::steady_clock::now();
        if (accumulated != last_emitted) {
          last_emitted = accumulated;
          emit_partial(accumulated);
        }
      }
    } else {
      std::string part = extract_json_field(vosk.partial_result(rec), "partial");
      if (!part.empty()) {
        std::string cand = accumulated.empty() ? part : (accumulated + " " + part);
        if (cand != last_emitted) {
          last_partial = cand;
          last_emitted = cand;
          last_speech_t = std::chrono::steady_clock::now();
          emit_partial(last_partial);
        }
      }
    }
  }

  std::string tail = extract_json_field(vosk.final_result(rec), "text");
  if (!tail.empty()) {
    if (!accumulated.empty()) accumulated += " ";
    accumulated += tail;
  }
  emit_final(!accumulated.empty() ? accumulated : last_partial, true);

  audio.close();
  vosk.rec_free(rec);
  vosk.model_free(model);
  return 0;
}

#else
int main() { return 1; }
#endif
