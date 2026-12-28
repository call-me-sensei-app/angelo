/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Metal Shading Language (MSL) compute shaders for Angelo v4.0.0 Mars Forge:
 *  - k_mars_sdf_eval_grid: Smooth-SDF CSG evaluator (primitives + smooth booleans + transforms)
 *  - k_mars_rpn_eval_grid: Sandboxed 32-slot RPN parametric surface & FBM math JIT
 */

#pragma once

static const char *kAngeloMarsForgeMSL = R"MSL(
#include <metal_stdlib>
using namespace metal;

struct MarsSdfOp {
  int opcode;
  int arg0;
  int arg1;
  float p[8];
};

struct MarsSdfParams {
  int num_ops;
  int has_xform;
  int nx;
  int ny;
  int nz;
  float bx0, by0, bz0;
  float dx, dy, dz;
};

struct MarsRpnInstr {
  int op;
  float imm;
};

struct MarsRpnParams {
  int len_x;
  int len_y;
  int len_z;
  int nu;
  int nv;
  float u0, du;
  float v0, dv;
};

inline float mars_clamp01(float v) {
  return clamp(v, 0.0f, 1.0f);
}

inline float mars_eval_prim(const MarsSdfOp op, float px, float py, float pz) {
  float s = (op.p[7] > 1e-7f) ? op.p[7] : 1.0f;
  float inv_s = 1.0f / s;
  float qx = (px - op.p[4]) * inv_s;
  float qy = (py - op.p[5]) * inv_s;
  float qz = (pz - op.p[6]) * inv_s;
  float d = 1e6f;

  switch (op.opcode) {
    case 0: { /* SPHERE(r) */
      float r = max(op.p[0], 0.0f);
      d = sqrt(qx * qx + qy * qy + qz * qz) - r;
      break;
    }
    case 1: { /* BOX(hx, hy, hz) */
      float dx = fabs(qx) - max(op.p[0], 0.0f);
      float dy = fabs(qy) - max(op.p[1], 0.0f);
      float dz = fabs(qz) - max(op.p[2], 0.0f);
      float mx = max(dx, 0.0f);
      float my = max(dy, 0.0f);
      float mz = max(dz, 0.0f);
      d = sqrt(mx * mx + my * my + mz * mz) + min(max(dx, max(dy, dz)), 0.0f);
      break;
    }
    case 2: { /* CYL(r, hh) Z-up */
      float dr = sqrt(qx * qx + qy * qy) - max(op.p[0], 0.0f);
      float dz = fabs(qz) - max(op.p[1], 0.0f);
      float mr = max(dr, 0.0f);
      float mz = max(dz, 0.0f);
      d = sqrt(mr * mr + mz * mz) + min(max(dr, dz), 0.0f);
      break;
    }
    case 3: { /* TORUS(R, r) in XY plane */
      float R = max(op.p[0], 0.0f);
      float r = max(op.p[1], 0.0f);
      float qr = sqrt(qx * qx + qy * qy) - R;
      d = sqrt(qr * qr + qz * qz) - r;
      break;
    }
    case 4: { /* CONE(r_bot, r_top, h) Z-up exact capped frustum */
      float r1 = max(op.p[0], 0.0f);
      float r2 = max(op.p[1], 0.0f);
      float hh = max(op.p[2] * 0.5f, 1e-6f);
      float qx_c = sqrt(qx * qx + qy * qy);
      float qy_c = qz;
      float k1x = r2;
      float k1y = hh;
      float k2x = r2 - r1;
      float k2y = 2.0f * hh;
      float ca_x = qx_c - min(qx_c, (qy_c < 0.0f) ? r1 : r2);
      float ca_y = fabs(qy_c) - hh;
      float k2_dot = max(k2x * k2x + k2y * k2y, 1e-12f);
      float t = mars_clamp01(((k1x - qx_c) * k2x + (k1y - qy_c) * k2y) / k2_dot);
      float cb_x = qx_c - k1x + k2x * t;
      float cb_y = qy_c - k1y + k2y * t;
      float sgn = (cb_x < 0.0f && ca_y < 0.0f) ? -1.0f : 1.0f;
      d = sgn * sqrt(min(ca_x * ca_x + ca_y * ca_y, cb_x * cb_x + cb_y * cb_y));
      break;
    }
    case 5: { /* CAPSULE(r, hh) Z-up */
      float r = max(op.p[0], 0.0f);
      float hh = max(op.p[1], 0.0f);
      float cz = qz - clamp(qz, -hh, hh);
      d = sqrt(qx * qx + qy * qy + cz * cz) - r;
      break;
    }
    default:
      d = 1e6f;
      break;
  }
  return d * s;
}

inline float mars_eval_bool(int opc, float a, float b, float k) {
  switch (opc) {
    case 10: return min(a, b);
    case 11: return max(a, -b);
    case 12: return max(a, b);
    case 13: {
      if (k <= 1e-6f) return min(a, b);
      float h = max(k - fabs(a - b), 0.0f) / k;
      return min(a, b) - h * h * k * 0.25f;
    }
    case 14: {
      if (k <= 1e-6f) return max(a, -b);
      float h = max(k - fabs(a + b), 0.0f) / k;
      return max(a, -b) + h * h * k * 0.25f;
    }
    case 15: {
      if (k <= 1e-6f) return max(a, b);
      float h = max(k - fabs(a - b), 0.0f) / k;
      return max(a, b) + h * h * k * 0.25f;
    }
    default:
      return a;
  }
}

kernel void k_mars_sdf_eval_grid(
    constant MarsSdfOp *ops [[buffer(0)]],
    device float *out_field [[buffer(1)]],
    constant MarsSdfParams &P [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
  int ix = int(gid.x);
  int iy = int(gid.y);
  int iz = int(gid.z);
  if (ix >= P.nx || iy >= P.ny || iz >= P.nz) return;

  float px = P.bx0 + float(ix) * P.dx;
  float py = P.by0 + float(iy) * P.dy;
  float pz = P.bz0 + float(iz) * P.dz;
  int nops = P.num_ops;
  float result = 1e6f;

  if (P.has_xform == 0) {
    float vals[64];
    for (int i = 0; i < nops; ++i) {
      MarsSdfOp op = ops[i];
      if (op.opcode <= 5) {
        vals[i] = mars_eval_prim(op, px, py, pz);
      } else if (op.opcode >= 10 && op.opcode <= 15) {
        float a = (op.arg0 >= 0 && op.arg0 < i) ? vals[op.arg0] : 1e6f;
        float b = (op.arg1 >= 0 && op.arg1 < i) ? vals[op.arg1] : 1e6f;
        vals[i] = mars_eval_bool(op.opcode, a, b, op.p[0]);
      } else {
        vals[i] = 1e6f;
      }
    }
    result = vals[nops - 1];
  } else {
    char st_node[64];
    uchar st_stage[64];
    float st_left[64];
    float tx_px[32];
    float tx_py[32];
    float tx_pz[32];
    float cur_x = px;
    float cur_y = py;
    float cur_z = pz;
    int sp = 1;
    st_node[0] = char(nops - 1);
    st_stage[0] = 0;
    st_left[0] = 1.0f;
    int tx_sp = 0;
    float ret_val = 1e6f;
    int steps = 0;

    while (sp > 0 && steps < 512) {
      ++steps;
      int top = sp - 1;
      int ni = int(st_node[top]);
      if (ni < 0 || ni >= nops) {
        ret_val = 1e6f;
        --sp;
        continue;
      }
      MarsSdfOp op = ops[ni];
      int opc = op.opcode;
      uchar stage = st_stage[top];

      if (opc <= 5) {
        ret_val = mars_eval_prim(op, cur_x, cur_y, cur_z);
        --sp;
      } else if (opc >= 10 && opc <= 15) {
        if (stage == 0) {
          st_stage[top] = 1;
          if (sp < 64) {
            st_node[sp] = char(op.arg0);
            st_stage[sp] = 0;
            st_left[sp] = 0.0f;
            ++sp;
          } else {
            ret_val = 1e6f;
            --sp;
          }
        } else if (stage == 1) {
          st_left[top] = ret_val;
          st_stage[top] = 2;
          if (sp < 64) {
            st_node[sp] = char(op.arg1);
            st_stage[sp] = 0;
            st_left[sp] = 0.0f;
            ++sp;
          } else {
            ret_val = 1e6f;
            --sp;
          }
        } else {
          ret_val = mars_eval_bool(opc, st_left[top], ret_val, op.p[0]);
          --sp;
        }
      } else if (opc == 20 || opc == 21) {
        if (stage == 0) {
          if (tx_sp < 32 && sp < 64) {
            tx_px[tx_sp] = cur_x;
            tx_py[tx_sp] = cur_y;
            tx_pz[tx_sp] = cur_z;
            ++tx_sp;
            if (opc == 20) {
              cur_x -= op.p[0];
              cur_y -= op.p[1];
              cur_z -= op.p[2];
              st_left[top] = 1.0f;
            } else {
              float sx = (fabs(op.p[0]) > 1e-6f) ? op.p[0] : 1.0f;
              float sy = (fabs(op.p[1]) > 1e-6f) ? op.p[1] : ((fabs(op.p[2]) <= 1e-6f) ? sx : 1.0f);
              float sz = (fabs(op.p[2]) > 1e-6f) ? op.p[2] : ((fabs(op.p[1]) <= 1e-6f) ? sx : 1.0f);
              cur_x /= sx;
              cur_y /= sy;
              cur_z /= sz;
              st_left[top] = min(fabs(sx), min(fabs(sy), fabs(sz)));
            }
            st_stage[top] = 1;
            st_node[sp] = char(op.arg0);
            st_stage[sp] = 0;
            st_left[sp] = 0.0f;
            ++sp;
          } else {
            ret_val = 1e6f;
            --sp;
          }
        } else {
          if (tx_sp > 0) {
            --tx_sp;
            cur_x = tx_px[tx_sp];
            cur_y = tx_py[tx_sp];
            cur_z = tx_pz[tx_sp];
          }
          ret_val *= st_left[top];
          --sp;
        }
      } else {
        ret_val = 1e6f;
        --sp;
      }
    }
    result = ret_val;
  }

  ulong idx = (ulong(iz) * ulong(P.ny) + ulong(iy)) * ulong(P.nx) + ulong(ix);
  out_field[idx] = isfinite(result) ? result : 1e6f;
}

/* Deterministic bit-exact 2D integer-hash value noise & 4-octave FBM */
inline float mars_hash2i(int x, int y) {
  uint h = uint(x) * 374761393u + uint(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

inline float mars_value_noise2d(float x, float y) {
  if (!isfinite(x) || !isfinite(y)) return 0.0f;
  x = clamp(x, -1e6f, 1e6f);
  y = clamp(y, -1e6f, 1e6f);
  float fx_fl = floor(x);
  float fy_fl = floor(y);
  int ix = int(fx_fl);
  int iy = int(fy_fl);
  float fx = x - fx_fl;
  float fy = y - fy_fl;
  float ux = fx * fx * (3.0f - 2.0f * fx);
  float uy = fy * fy * (3.0f - 2.0f * fy);
  float n00 = mars_hash2i(ix, iy);
  float n10 = mars_hash2i(ix + 1, iy);
  float n01 = mars_hash2i(ix, iy + 1);
  float n11 = mars_hash2i(ix + 1, iy + 1);
  float nx0 = n00 + ux * (n10 - n00);
  float nx1 = n01 + ux * (n11 - n01);
  return nx0 + uy * (nx1 - nx0);
}

inline float mars_fbm2d(float x, float y) {
  float sum = 0.0f;
  float amp = 0.5f;
  float freq = 1.0f;
  for (int oct = 0; oct < 4; ++oct) {
    sum += amp * mars_value_noise2d(x * freq, y * freq);
    freq *= 2.0f;
    amp *= 0.5f;
  }
  return sum;
}

inline float mars_safe_pow(float a, float b) {
  if (!isfinite(a) || !isfinite(b)) return 0.0f;
  if (a == 0.0f) return (b == 0.0f) ? 1.0f : 0.0f;
  if (a > 0.0f) {
    float r = pow(a, b);
    return isfinite(r) ? r : 0.0f;
  }
  float rb = round(b);
  if (fabs(b - rb) < 1e-5f) {
    float r = pow(fabs(a), rb);
    if (!isfinite(r)) return 0.0f;
    int ib = int(rb);
    return (ib & 1) ? -r : r;
  }
  return 0.0f;
}

inline float mars_eval_rpn(
    constant MarsRpnInstr *prog,
    int len,
    float u,
    float v,
    float x,
    float y,
    float fi,
    float fj,
    float fallback_val)
{
  if (len <= 0) return fallback_val;
  float stk[32];
  int sp = 0;
  for (int k = 0; k < len; ++k) {
    MarsRpnInstr ins = prog[k];
    int op = ins.op;
    if (op <= 6) {
      float val = 0.0f;
      switch (op) {
        case 0: val = ins.imm; break;
        case 1: val = u; break;
        case 2: val = v; break;
        case 3: val = x; break;
        case 4: val = y; break;
        case 5: val = fi; break;
        case 6: val = fj; break;
        default: val = 0.0f; break;
      }
      if (sp < 32) stk[sp++] = val;
      else stk[31] = val;
    } else if (op >= 10 && op <= 17) {
      float b = (sp > 0) ? stk[--sp] : 0.0f;
      float a = (sp > 0) ? stk[--sp] : 0.0f;
      float r = 0.0f;
      switch (op) {
        case 10: r = a + b; break;
        case 11: r = a - b; break;
        case 12: r = a * b; break;
        case 13: r = (fabs(b) > 1e-12f) ? (a / b) : 0.0f; break;
        case 14: r = mars_safe_pow(a, b); break;
        case 15: r = (fabs(b) > 1e-12f) ? fmod(a, b) : 0.0f; break;
        case 16: r = min(a, b); break;
        case 17: r = max(a, b); break;
        default: r = 0.0f; break;
      }
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    } else if (op >= 20 && op <= 29) {
      float a = (sp > 0) ? stk[--sp] : 0.0f;
      float r = 0.0f;
      switch (op) {
        case 20: r = -a; break;
        case 21: r = fabs(a); break;
        case 22: r = sin(a); break;
        case 23: r = cos(a); break;
        case 24: r = tan(a); break;
        case 25: r = (a > 0.0f) ? sqrt(a) : 0.0f; break;
        case 26: r = exp(clamp(a, -80.0f, 80.0f)); break;
        case 27: r = (a > 1e-30f) ? log(a) : 0.0f; break;
        case 28: r = floor(a); break;
        case 29: r = mars_clamp01(a); break;
        default: r = 0.0f; break;
      }
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    } else if (op == 30 || op == 31) {
      float ny = (sp > 0) ? stk[--sp] : 0.0f;
      float nx = (sp > 0) ? stk[--sp] : 0.0f;
      float r = (op == 30) ? mars_value_noise2d(nx, ny) : mars_fbm2d(nx, ny);
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
  }
  float out = (sp > 0) ? stk[sp - 1] : fallback_val;
  return isfinite(out) ? out : 0.0f;
}

kernel void k_mars_rpn_eval_grid(
    constant MarsRpnInstr *prog_x [[buffer(0)]],
    constant MarsRpnInstr *prog_y [[buffer(1)]],
    constant MarsRpnInstr *prog_z [[buffer(2)]],
    device float *out_xyz [[buffer(3)]],
    constant MarsRpnParams &P [[buffer(4)]],
    uint2 gid [[thread_position_in_grid]])
{
  int iu = int(gid.x);
  int iv = int(gid.y);
  if (iu >= P.nu || iv >= P.nv) return;

  float fi = float(iu);
  float fj = float(iv);
  float u = P.u0 + fi * P.du;
  float v = P.v0 + fj * P.dv;

  float x = (P.len_x > 0) ? mars_eval_rpn(prog_x, P.len_x, u, v, u, v, fi, fj, u) : u;
  float y = (P.len_y > 0) ? mars_eval_rpn(prog_y, P.len_y, u, v, x, v, fi, fj, v) : v;
  float z = (P.len_z > 0) ? mars_eval_rpn(prog_z, P.len_z, u, v, x, y, fi, fj, 0.0f) : 0.0f;

  ulong idx = (ulong(iv) * ulong(P.nu) + ulong(iu)) * 3ul;
  out_xyz[idx + 0ul] = x;
  out_xyz[idx + 1ul] = y;
  out_xyz[idx + 2ul] = z;
}
)MSL";
