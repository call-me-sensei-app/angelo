

// DO NOT EDIT !
// This file is generated using the MantaFlow preprocessor (prep generate).

/******************************************************************************
 *
 * MantaFlow fluid solver framework
 * Copyright 2011-2020 Tobias Pfaff, Nils Thuerey
 *
 * This program is free software, distributed under the terms of the
 * Apache License, Version 2.0
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Helper functions to handle file IO
 *
 ******************************************************************************/

#include <cstdio>
#include <fstream>

#include "mantaio.h"

#if OPENVDB == 1
#  include "openvdb/openvdb.h"
#endif

#if NO_ZLIB != 1
extern "C" {
#  include <zlib.h>
}
#endif

#if defined(WIN32) || defined(_WIN32)
#  include <windows.h>
#  include <string>
#endif

using namespace std;

namespace Manta {

#if defined(WIN32) || defined(_WIN32)
static wstring stringToWstring(const char *str)
{
  const int length_wc = MultiByteToWideChar(CP_UTF8, 0, str, strlen(str), nullptr, 0);
  wstring strWide(length_wc, 0);
  MultiByteToWideChar(CP_UTF8, 0, str, strlen(str), &strWide[0], length_wc);
  return strWide;
}
#endif  // WIN32==1

void *safeGzopen(const char *filename, const char *mode)
{
#if NO_ZLIB != 1
  gzFile gzfile;

#  if defined(WIN32) || defined(_WIN32)
  wstring filenameWide = stringToWstring(filename);
  gzfile = gzopen_w(filenameWide.c_str(), mode);
#  else
  gzfile = gzopen(filename, mode);
#  endif

  return gzfile;
#else
  debMsg("safeGzopen not supported without zlib", 1);
  return nullptr;
#endif  // NO_ZLIB != 1
}

bool safeGzwrite(void *gzf_ptr, const void *buf, size_t len)
{
#if NO_ZLIB != 1
  if (!gzf_ptr) {
    return false;
  }
  gzFile gzf = (gzFile)gzf_ptr;
  const unsigned char *bytes = static_cast<const unsigned char *>(buf);
  size_t remaining = len;
  while (remaining > 0) {
    const unsigned int chunk = remaining > 0x40000000U ? 0x40000000U :
                                                         static_cast<unsigned int>(remaining);
    const int written = gzwrite(gzf, bytes, chunk);
    if (written <= 0 || static_cast<unsigned int>(written) != chunk) {
      return false;
    }
    bytes += static_cast<size_t>(written);
    remaining -= static_cast<size_t>(written);
  }
  return true;
#else
  (void)gzf_ptr;
  (void)buf;
  (void)len;
  debMsg("safeGzwrite not supported without zlib", 1);
  return false;
#endif  // NO_ZLIB != 1
}

bool safeGzfinish(void *gzf_ptr, bool writes_ok)
{
#if NO_ZLIB != 1
  if (!gzf_ptr) {
    return false;
  }
  gzFile gzf = (gzFile)gzf_ptr;
  int errnum = Z_OK;
  gzerror(gzf, &errnum);
  const int close_status = gzclose(gzf);
  return writes_ok && (errnum == Z_OK) && (close_status == Z_OK);
#else
  (void)gzf_ptr;
  (void)writes_ok;
  return false;
#endif  // NO_ZLIB != 1
}

bool safeOfstreamFinish(std::ofstream &ofs)
{
  ofs.flush();
  const bool flushed = ofs.good();
  ofs.close();
  return flushed && !ofs.fail() && !ofs.bad();
}

bool safeFcloseWrite(FILE *fp, bool writes_ok)
{
  if (!fp) {
    return false;
  }
  const bool flushed = writes_ok && (fflush(fp) == 0) && !ferror(fp);
  const bool closed = (fclose(fp) == 0);
  return writes_ok && flushed && closed;
}

#if defined(OPENVDB)
// Convert from OpenVDB value to Manta value.
template<class S, class T> void convertFrom(S &in, T *out)
{
  errMsg("OpenVDB convertFrom Warning: Unsupported type conversion");
}

template<> void convertFrom(int &in, int *out)
{
  (*out) = in;
}

template<> void convertFrom(float &in, Real *out)
{
  (*out) = (Real)in;
}

template<> void convertFrom(openvdb::Vec3s &in, Vec3 *out)
{
  (*out).x = in.x();
  (*out).y = in.y();
  (*out).z = in.z();
}

template<> void convertFrom(openvdb::Vec3i &in, Vec3i *out)
{
  (*out).x = in.x();
  (*out).y = in.y();
  (*out).z = in.z();
}

// Convert to OpenVDB value from Manta value.
template<class S, class T> void convertTo(S *out, T &in)
{
  errMsg("OpenVDB convertTo Warning: Unsupported type conversion");
}

template<> void convertTo(int *out, int &in)
{
  (*out) = in;
}

template<> void convertTo(float *out, Real &in)
{
  (*out) = (float)in;
}

template<> void convertTo(openvdb::Vec3s *out, Vec3 &in)
{
  (*out).x() = in.x;
  (*out).y() = in.y;
  (*out).z() = in.z;
}
#endif  // OPENVDB==1

}  // namespace Manta
