/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include "gpu_uniform_buffer_private.hh"

namespace blender::gpu {

class DummyUniformBuf : public UniformBuf {
 public:
  DummyUniformBuf(size_t size, const char *name) : UniformBuf(size, name) {}
  ~DummyUniformBuf() override = default;

  void update(const void * /*data*/) override {}
  void clear_to_zero() override {}
  void bind(int /*slot*/) override {}
  void bind_as_ssbo(int /*slot*/) override {}
  void unbind() override {}
};

}  // namespace blender::gpu
