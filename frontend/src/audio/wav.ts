/** Hàm thuần xử lý tín hiệu PCM: trộn mono, resample và mã hóa WAV PCM 16-bit mono. */

const WAV_HEADER_BYTES = 44;
const PCM_FORMAT = 1;
const MONO_CHANNELS = 1;
const BITS_PER_SAMPLE = 16;
const BYTES_PER_SAMPLE = BITS_PER_SAMPLE / 8;

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/** Trộn nhiều kênh âm thanh về 1 kênh mono bằng trung bình cộng. */
export function mixToMono(channels: readonly Float32Array[]): Float32Array {
  if (channels.length === 0) {
    return new Float32Array(0);
  }
  const length = channels[0].length;
  if (channels.length === 1) {
    return new Float32Array(channels[0]);
  }
  const mono = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    let sum = 0;
    for (let ch = 0; ch < channels.length; ch += 1) {
      sum += channels[ch][i] ?? 0;
    }
    mono[i] = sum / channels.length;
  }
  return mono;
}

/** Nối danh sách các đoạn PCM Float32Array thành một mảng liên tục. */
export function concatFloat32Arrays(chunks: readonly Float32Array[]): Float32Array {
  let totalLength = 0;
  for (const chunk of chunks) {
    totalLength += chunk.length;
  }
  const merged = new Float32Array(totalLength);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.length;
  }
  return merged;
}

/** Kết quả cắt một đoạn PCM theo trần số mẫu tối đa. */
export interface CapChunkResult {
  accepted: Float32Array;
  totalSamples: number;
  reachedLimit: boolean;
}

/** Cắt đoạn PCM mới nhận để tổng số mẫu không vượt `maxSamples`. */
export function capChunkToSampleLimit(
  chunk: Float32Array,
  currentSamples: number,
  maxSamples: number,
): CapChunkResult {
  const safeMax = Math.max(0, Math.floor(maxSamples));
  const remaining = safeMax - currentSamples;
  if (remaining <= 0) {
    return {
      accepted: new Float32Array(0),
      totalSamples: currentSamples,
      reachedLimit: true,
    };
  }
  if (chunk.length >= remaining) {
    const accepted = chunk.length === remaining ? chunk : chunk.slice(0, remaining);
    return {
      accepted,
      totalSamples: currentSamples + accepted.length,
      reachedLimit: true,
    };
  }
  return {
    accepted: chunk,
    totalSamples: currentSamples + chunk.length,
    reachedLimit: false,
  };
}

/** Cắt mảng PCM sao cho thời lượng không vượt quá `maxDurationSeconds`. */
export function trimSamplesToMaxDuration(
  samples: Float32Array,
  sampleRate: number,
  maxDurationSeconds: number,
): Float32Array {
  if (sampleRate <= 0 || maxDurationSeconds < 0) {
    throw new RangeError("Tần số lấy mẫu phải dương và thời lượng tối đa không âm.");
  }
  const maxSamples = Math.floor(sampleRate * maxDurationSeconds);
  if (samples.length <= maxSamples) {
    return samples;
  }
  return samples.subarray(0, maxSamples);
}

/** Đổi tần số lấy mẫu (lọc thông thấp trung bình hộp khi giảm tần số, nội suy tuyến tính khi tăng); giữ nguyên nếu cùng tần số. */
export function resample(samples: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate <= 0 || toRate <= 0) {
    throw new RangeError("Tần số lấy mẫu phải lớn hơn 0.");
  }
  if (fromRate === toRate || samples.length === 0) {
    return new Float32Array(samples);
  }
  const ratio = fromRate / toRate;
  const outputLength = Math.max(1, Math.round(samples.length / ratio));
  const output = new Float32Array(outputLength);

  if (fromRate > toRate) {
    // Trung bình hộp theo tỉ lệ giúp lọc thông thấp chống aliasing khi giảm tần số.
    for (let i = 0; i < outputLength; i += 1) {
      const start = i * ratio;
      const end = Math.min(samples.length, (i + 1) * ratio);
      const firstIdx = Math.floor(start);
      const lastIdx = Math.min(samples.length - 1, Math.floor(end));
      let weightedSum = 0;
      let weightSum = 0;
      for (let j = firstIdx; j <= lastIdx; j += 1) {
        const weight = Math.min(end, j + 1) - Math.max(start, j);
        if (weight > 0) {
          weightedSum += samples[j] * weight;
          weightSum += weight;
        }
      }
      output[i] =
        weightSum > 0
          ? weightedSum / weightSum
          : samples[Math.min(firstIdx, samples.length - 1)];
    }
    return output;
  }

  for (let i = 0; i < outputLength; i += 1) {
    const position = i * ratio;
    const leftIndex = Math.floor(position);
    const rightIndex = Math.min(leftIndex + 1, samples.length - 1);
    const fraction = position - leftIndex;
    output[i] = samples[leftIndex] + (samples[rightIndex] - samples[leftIndex]) * fraction;
  }
  return output;
}

/** Resample, cắt tối đa theo trần giây và mã hóa thành WAV PCM 16-bit mono. */
export function buildCappedWav(
  samples: Float32Array,
  sourceSampleRate: number,
  targetSampleRate: number,
  maxDurationSeconds: number,
): { blob: Blob; durationSeconds: number; sampleCount: number } {
  const resampled = resample(samples, sourceSampleRate, targetSampleRate);
  const capped = trimSamplesToMaxDuration(resampled, targetSampleRate, maxDurationSeconds);
  const blob = encodeWav(capped, targetSampleRate);
  return {
    blob,
    durationSeconds: capped.length / targetSampleRate,
    sampleCount: capped.length,
  };
}

/** Mã hóa mẫu PCM Float32 [-1, 1] thành Blob WAV PCM 16-bit mono có header RIFF 44 byte chuẩn. */
export function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  if (!Number.isInteger(sampleRate) || sampleRate <= 0) {
    throw new RangeError("Tần số lấy mẫu WAV phải là số nguyên dương.");
  }

  const dataByteLength = samples.length * BYTES_PER_SAMPLE;
  const buffer = new ArrayBuffer(WAV_HEADER_BYTES + dataByteLength);
  const view = new DataView(buffer);

  // Header RIFF/WAVE
  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + dataByteLength, true);
  writeAscii(view, 8, "WAVE");

  // Chunk "fmt "
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, PCM_FORMAT, true);
  view.setUint16(22, MONO_CHANNELS, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * MONO_CHANNELS * BYTES_PER_SAMPLE, true);
  view.setUint16(32, MONO_CHANNELS * BYTES_PER_SAMPLE, true);
  view.setUint16(34, BITS_PER_SAMPLE, true);

  // Chunk "data"
  writeAscii(view, 36, "data");
  view.setUint32(40, dataByteLength, true);

  let offset = WAV_HEADER_BYTES;
  for (let i = 0; i < samples.length; i += 1) {
    const raw = samples[i];
    const clamped = Number.isFinite(raw) ? Math.max(-1, Math.min(1, raw)) : 0;
    const int16 = clamped < 0 ? Math.round(clamped * 0x8000) : Math.round(clamped * 0x7fff);
    view.setInt16(offset, int16, true);
    offset += BYTES_PER_SAMPLE;
  }

  return new Blob([buffer], { type: "audio/wav" });
}
