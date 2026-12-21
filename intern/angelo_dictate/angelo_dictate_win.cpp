// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Angelo on-device Windows offline voice dictation helper (`Helpers/angelo_dictate.exe`).
// Uses Windows SAPI 5.4 In-Proc Speech Recognition (`CLSID_SpInprocRecognizer` + `CLSID_SpMMAudioIn`)
// with zero external dependencies and zero network traffic.

#include "angelo_dictate_common.hh"

#ifdef _WIN32

#include <windows.h>
#include <objbase.h>
#include <sapi.h>

#include <atomic>
#include <chrono>
#include <string>

namespace {

// Pure COM helpers replacing <sphelper.h> so we have zero ATL (<atlbase.h>) dependency.
#ifndef SPFEI
#  define SPFEI(SPEI_ord) ((1ULL << (SPEI_ord)) | (1ULL << SPEI_RESERVED1) | (1ULL << SPEI_RESERVED2))
#endif

HRESULT find_best_sapi_token(const wchar_t *category_id,
                             const wchar_t *req_attrs,
                             const wchar_t *opt_attrs,
                             ISpObjectToken **out_token) {
  if (!out_token) {
    return E_POINTER;
  }
  *out_token = nullptr;
  ISpObjectTokenCategory *cat = nullptr;
  HRESULT hr = CoCreateInstance(
      CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL, IID_ISpObjectTokenCategory,
      reinterpret_cast<void **>(&cat));
  if (FAILED(hr) || !cat) {
    return FAILED(hr) ? hr : E_FAIL;
  }
  hr = cat->SetId(category_id, FALSE);
  IEnumSpObjectTokens *enum_toks = nullptr;
  if (SUCCEEDED(hr)) {
    hr = cat->EnumTokens(req_attrs, opt_attrs, &enum_toks);
  }
  cat->Release();
  if (FAILED(hr) || !enum_toks) {
    return FAILED(hr) ? hr : E_FAIL;
  }
  ULONG fetched = 0;
  hr = enum_toks->Next(1, out_token, &fetched);
  enum_toks->Release();
  if (hr == S_OK && fetched == 1 && *out_token) {
    return S_OK;
  }
  *out_token = nullptr;
  return E_FAIL;
}

HRESULT create_default_audio_in(ISpAudio **out_audio) {
  if (!out_audio) {
    return E_POINTER;
  }
  *out_audio = nullptr;
  ISpObjectToken *tok = nullptr;
  HRESULT hr = find_best_sapi_token(SPCAT_AUDIOIN, nullptr, nullptr, &tok);
  if (FAILED(hr) || !tok) {
    return FAILED(hr) ? hr : E_FAIL;
  }
  hr = tok->CreateInstance(nullptr, CLSCTX_ALL, IID_ISpAudio, reinterpret_cast<void **>(out_audio));
  tok->Release();
  return hr;
}

void clear_sapi_event(SPEVENT *ev) {
  if (!ev) {
    return;
  }
  if (ev->elParamType == SPET_LPARAM_IS_OBJECT && ev->lParam) {
    reinterpret_cast<IUnknown *>(ev->lParam)->Release();
  } else if ((ev->elParamType == SPET_LPARAM_IS_STRING ||
              ev->elParamType == SPET_LPARAM_IS_POINTER) &&
             ev->lParam) {
    CoTaskMemFree(reinterpret_cast<void *>(ev->lParam));
  }
  *ev = {};
}

std::atomic<bool> g_stop_requested{false};

BOOL WINAPI console_ctrl_handler(DWORD ctrl_type) {
  if (ctrl_type == CTRL_C_EVENT || ctrl_type == CTRL_BREAK_EVENT || ctrl_type == CTRL_CLOSE_EVENT) {
    g_stop_requested.store(true);
    return TRUE;
  }
  return FALSE;
}

std::string wide_to_utf8(const wchar_t *wstr) {
  if (!wstr || !wstr[0]) {
    return "";
  }
  int len = WideCharToMultiByte(CP_UTF8, 0, wstr, -1, nullptr, 0, nullptr, nullptr);
  if (len <= 1) {
    return "";
  }
  std::string out(static_cast<size_t>(len - 1), '\0');
  WideCharToMultiByte(CP_UTF8, 0, wstr, -1, out.data(), len, nullptr, nullptr);
  return out;
}

std::wstring utf8_to_wide(const std::string &str) {
  if (str.empty()) {
    return L"";
  }
  int len = MultiByteToWideChar(CP_UTF8, 0, str.c_str(), -1, nullptr, 0);
  if (len <= 1) {
    return L"";
  }
  std::wstring out(static_cast<size_t>(len - 1), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, str.c_str(), -1, out.data(), len);
  return out;
}

// Check Windows Privacy microphone consent (HKCU CapabilityAccessManager\ConsentStore\microphone).
std::string check_mic_consent() {
  HKEY key = nullptr;
  const wchar_t *subkey =
      L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone";
  if (RegOpenKeyExW(HKEY_CURRENT_USER, subkey, 0, KEY_READ, &key) != ERROR_SUCCESS) {
    return "authorized";  // Classic desktop fallback when key absent.
  }
  wchar_t val[64] = {};
  DWORD cb = sizeof(val);
  DWORD type = 0;
  std::string result = "authorized";
  if (RegQueryValueExW(key, L"Value", nullptr, &type, reinterpret_cast<LPBYTE>(val), &cb) ==
          ERROR_SUCCESS &&
      type == REG_SZ) {
    std::string v = wide_to_utf8(val);
    if (v == "Deny") {
      result = "denied";
    }
  }
  RegCloseKey(key);
  return result;
}

std::string default_system_locale() {
  wchar_t buf[LOCALE_NAME_MAX_LENGTH] = {};
  if (GetUserDefaultLocaleName(buf, LOCALE_NAME_MAX_LENGTH) > 0) {
    return wide_to_utf8(buf);
  }
  return "en-US";
}

// Map BCP-47 locale (e.g., "en-US") to hex LCID string for SAPI token lookup.
std::wstring lcid_hex_for_locale(const std::string &bcp47) {
  if (bcp47.empty()) {
    return L"";
  }
  std::wstring wloc = utf8_to_wide(bcp47);
  LCID lcid = LocaleNameToLCID(wloc.c_str(), 0);
  if (lcid == 0) {
    return L"";
  }
  wchar_t hex[16] = {};
  swprintf_s(hex, L"%x", static_cast<unsigned int>(lcid & 0xFFFF));
  return std::wstring(hex);
}

bool find_sapi_recognizer_token(const std::string &locale,
                                ISpObjectToken **out_token,
                                bool *out_exact_match) {
  if (out_token) {
    *out_token = nullptr;
  }
  if (out_exact_match) {
    *out_exact_match = false;
  }
  std::wstring lang_hex = lcid_hex_for_locale(locale);
  std::wstring req_attr = lang_hex.empty() ? L"" : (L"Language=" + lang_hex);
  ISpObjectToken *tok = nullptr;
  HRESULT hr = find_best_sapi_token(
      SPCAT_RECOGNIZERS, req_attr.empty() ? nullptr : req_attr.c_str(), nullptr, &tok);
  bool exact = SUCCEEDED(hr) && tok != nullptr;
  if (!exact) {
    // Fall back to default installed offline Windows Speech recognizer.
    hr = find_best_sapi_token(SPCAT_RECOGNIZERS, nullptr, nullptr, &tok);
  }
  if (SUCCEEDED(hr) && tok) {
    if (out_exact_match) {
      *out_exact_match = exact;
    }
    if (out_token) {
      *out_token = tok;
    } else {
      tok->Release();
    }
    return true;
  }
  return false;
}

bool has_audio_input_device() {
  ISpObjectToken *audio_tok = nullptr;
  HRESULT hr = find_best_sapi_token(SPCAT_AUDIOIN, nullptr, nullptr, &audio_tok);
  if (SUCCEEDED(hr) && audio_tok) {
    audio_tok->Release();
    return true;
  }
  return false;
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

  HRESULT hr_com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
  if (FAILED(hr_com)) {
    emit_error("com_init_failed", "Failed to initialize Windows COM for SAPI speech recognition.");
    return 1;
  }

  const std::string eff_locale = cfg.locale.empty() ? default_system_locale() : cfg.locale;
  const std::string mic_auth = check_mic_consent();
  const bool authorized = (mic_auth == "authorized");

  ISpObjectToken *rec_token = nullptr;
  bool exact_locale = false;
  const bool has_rec = find_sapi_recognizer_token(eff_locale, &rec_token, &exact_locale);
  const bool has_mic = has_audio_input_device();
  const std::string reported_locale = exact_locale ? eff_locale : default_system_locale();
  const bool available = has_rec && has_mic;

  if (cfg.probe_only) {
    std::string detail;
    if (!has_rec) {
      detail = "No offline Windows Speech (SAPI) recognition pack installed for this language.";
    } else if (!has_mic) {
      detail = "No active microphone input device detected.";
    } else if (!exact_locale && !cfg.locale.empty()) {
      detail = "Requested locale '" + eff_locale + "' pack unavailable; using default offline recognizer (" +
               reported_locale + ").";
    }
    emit_probe("windows", "windows_sapi5", reported_locale, available, has_rec, authorized, mic_auth, "", detail);
    if (rec_token) {
      rec_token->Release();
    }
    CoUninitialize();
    return 0;
  }

  if (!authorized) {
    emit_error("permission_denied", "Windows microphone permission is denied in Settings > Privacy > Microphone.");
    if (rec_token) rec_token->Release();
    CoUninitialize();
    return 1;
  }
  if (!available) {
    emit_error("unavailable", has_rec ? "No microphone input device detected."
                                      : "Offline Windows Speech recognition engine is unavailable.");
    if (rec_token) rec_token->Release();
    CoUninitialize();
    return 1;
  }

  SetConsoleCtrlHandler(console_ctrl_handler, TRUE);

  ISpRecognizer *recognizer = nullptr;
  ISpRecoContext *reco_ctx = nullptr;
  ISpRecoGrammar *grammar = nullptr;
  ISpAudio *audio_in = nullptr;
  std::string accumulated;
  std::string last_partial;
  int exit_code = 0;

  do {
    if (FAILED(CoCreateInstance(CLSID_SpInprocRecognizer, nullptr, CLSCTX_ALL, IID_ISpRecognizer,
                                reinterpret_cast<void **>(&recognizer)))) {
      emit_error("sapi_create_failed", "Could not create SAPI in-process speech recognizer.");
      exit_code = 1;
      break;
    }
    if (rec_token && FAILED(recognizer->SetRecognizer(rec_token))) {
      emit_error("sapi_recognizer_failed", "Could not bind offline Windows SAPI recognizer token.");
      exit_code = 1;
      break;
    }
    if (FAILED(create_default_audio_in(&audio_in)) ||
        FAILED(recognizer->SetInput(audio_in, TRUE))) {
      emit_error("audio_input_failed", "Could not open default Windows microphone input.");
      exit_code = 1;
      break;
    }
    if (FAILED(recognizer->CreateRecoContext(&reco_ctx))) {
      emit_error("reco_context_failed", "Could not create SAPI recognition context.");
      exit_code = 1;
      break;
    }
    const ULONGLONG interest = SPFEI(SPEI_HYPOTHESIS) | SPFEI(SPEI_RECOGNITION) | SPFEI(SPEI_END_SR_STREAM);
    reco_ctx->SetInterest(interest, interest);
    reco_ctx->SetNotifyWin32Event();
    HANDLE h_ev = reco_ctx->GetNotifyEventHandle();

    if (FAILED(reco_ctx->CreateGrammar(1, &grammar)) ||
        FAILED(grammar->LoadDictation(nullptr, SPLO_STATIC)) ||
        FAILED(grammar->SetDictationState(SPRS_ACTIVE))) {
      emit_error("dictation_grammar_failed", "Could not activate offline Windows SAPI dictation grammar.");
      exit_code = 1;
      break;
    }

    emit_ready(eff_locale, true, "windows_sapi5");
    auto start_t = std::chrono::steady_clock::now();
    auto last_speech_t = start_t;
    bool got_recognition = false;

    while (!g_stop_requested.load()) {
      auto now = std::chrono::steady_clock::now();
      auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(now - start_t).count();
      if (elapsed >= cfg.max_seconds) {
        break;
      }
      // End cleanly 2.0s after the final recognized phrase so single-utterance dictation feels crisp.
      if (got_recognition &&
          std::chrono::duration_cast<std::chrono::milliseconds>(now - last_speech_t).count() >= 2000) {
        break;
      }
      DWORD wait_res = WaitForSingleObject(h_ev, 200);
      if (wait_res == WAIT_OBJECT_0) {
        SPEVENT ev{};
        while (reco_ctx->GetEvents(1, &ev, nullptr) == S_OK) {
          if (ev.eEventId == SPEI_HYPOTHESIS || ev.eEventId == SPEI_RECOGNITION) {
            ISpRecoResult *reco_res = reinterpret_cast<ISpRecoResult *>(ev.lParam);
            if (reco_res) {
              wchar_t *wtext = nullptr;
              if (SUCCEEDED(reco_res->GetText(SP_GETWHOLEPHRASE, SP_GETWHOLEPHRASE, TRUE, &wtext, nullptr)) && wtext) {
                std::string utext = wide_to_utf8(wtext);
                CoTaskMemFree(wtext);
                if (!utext.empty()) {
                  last_speech_t = std::chrono::steady_clock::now();
                  if (ev.eEventId == SPEI_HYPOTHESIS) {
                    last_partial = accumulated.empty() ? utext : (accumulated + " " + utext);
                    emit_partial(last_partial);
                  } else {
                    if (!accumulated.empty()) accumulated += " ";
                    accumulated += utext;
                    got_recognition = true;
                    emit_partial(accumulated);
                  }
                }
              }
            }
          }
          clear_sapi_event(&ev);
        }
      }
    }

    grammar->SetDictationState(SPRS_INACTIVE);
    const std::string final_text = !accumulated.empty() ? accumulated : last_partial;
    emit_final(final_text, true);
  } while (false);

  if (grammar) grammar->Release();
  if (reco_ctx) reco_ctx->Release();
  if (audio_in) audio_in->Release();
  if (recognizer) recognizer->Release();
  if (rec_token) rec_token->Release();
  CoUninitialize();
  return exit_code;
}

#else
int main() { return 1; }
#endif
