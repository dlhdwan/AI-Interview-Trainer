import { describe, expect, it } from "vitest";
import {
  buildCappedWav,
  capChunkToSampleLimit,
  encodeWav,
  mixToMono,
  resample,
  trimSamplesToMaxDuration,
} from "./wav";

async function blobToArrayBuffer(blob: Blob): Promise<ArrayBuffer> {
  if (typeof blob.arrayBuffer === "function") {
    return blob.arrayBuffer();
  }
  return new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(blob);
  });
}

function readAscii(view: DataView, start: number, length: number): string {
  let out = "";
  for (let i = 0; i < length; i += 1) {
    out += String.fromCharCode(view.getUint8(start + i));
  }
  return out;
}

describe("encodeWav", () => {
  it("tạo header RIFF/WAVE/fmt/data chuẩn PCM 16-bit mono và độ dài data = n * 2", async () => {
    const samples = new Float32Array([0, 0.5, -0.5, 1, -1]);
    const blob = encodeWav(samples, 16_000);
    expect(blob.type).toBe("audio/wav");

    const buf = await blobToArrayBuffer(blob);
    const view = new DataView(buf);

    expect(buf.byteLength).toBe(44 + samples.length * 2);
    expect(readAscii(view, 0, 4)).toBe("RIFF");
    expect(view.getUint32(4, true)).toBe(36 + samples.length * 2);
    expect(readAscii(view, 8, 4)).toBe("WAVE");
    expect(readAscii(view, 12, 4)).toBe("fmt ");
    expect(view.getUint32(16, true)).toBe(16);
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // 1 kênh mono
    expect(view.getUint32(24, true)).toBe(16_000); // sampleRate
    expect(view.getUint32(28, true)).toBe(32_000); // byteRate = 16000 * 2
    expect(view.getUint16(32, true)).toBe(2); // blockAlign
    expect(view.getUint16(34, true)).toBe(16); // bitsPerSample
    expect(readAscii(view, 36, 4)).toBe("data");
    expect(view.getUint32(40, true)).toBe(samples.length * 2);

    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(50, true)).toBe(32_767);
    expect(view.getInt16(52, true)).toBe(-32_768);
  });

  it("clamp mẫu vượt ngoài khoảng [-1, 1]", async () => {
    const samples = new Float32Array([2.5, -3.2, Number.NaN]);
    const blob = encodeWav(samples, 16_000);
    const view = new DataView(await blobToArrayBuffer(blob));

    expect(view.getInt16(44, true)).toBe(32_767);
    expect(view.getInt16(46, true)).toBe(-32_768);
    expect(view.getInt16(48, true)).toBe(0);
  });
});

describe("resample", () => {
  it("chuyển 48000 Hz và 44100 Hz về 16000 Hz ra đúng số mẫu", () => {
    const input48 = new Float32Array(48_000);
    for (let i = 0; i < input48.length; i += 1) {
      input48[i] = Math.sin((2 * Math.PI * 440 * i) / 48_000);
    }
    const output48 = resample(input48, 48_000, 16_000);
    expect(output48.length).toBe(16_000);

    const input44 = new Float32Array(44_100);
    for (let i = 0; i < input44.length; i += 1) {
      input44[i] = Math.sin((2 * Math.PI * 440 * i) / 44_100);
    }
    const output44 = resample(input44, 44_100, 16_000);
    expect(output44.length).toBe(16_000);
  });

  it("lọc thông thấp khi giảm tần số giúp suy giảm thành phần tần số cao 16 kHz tại 48 kHz", () => {
    const sampleCount = 48_000;
    const highFreq = new Float32Array(sampleCount);
    const lowFreq = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i += 1) {
      highFreq[i] = Math.cos((2 * Math.PI * 16_000 * i) / 48_000);
      lowFreq[i] = Math.sin((2 * Math.PI * 440 * i) / 48_000);
    }

    const downHigh = resample(highFreq, 48_000, 16_000);
    const downLow = resample(lowFreq, 48_000, 16_000);

    let maxHigh = 0;
    for (let i = 0; i < downHigh.length; i += 1) {
      maxHigh = Math.max(maxHigh, Math.abs(downHigh[i]));
    }
    let maxLow = 0;
    for (let i = 0; i < downLow.length; i += 1) {
      maxLow = Math.max(maxLow, Math.abs(downLow[i]));
    }

    expect(maxHigh).toBeLessThan(0.01);
    expect(maxLow).toBeGreaterThan(0.9);
  });

  it("giữ nguyên mẫu khi cùng tần số lấy mẫu", () => {
    const input = new Float32Array([0.1, -0.2, 0.3]);
    const output = resample(input, 16_000, 16_000);
    expect(output).toEqual(input);
    expect(output).not.toBe(input);
  });
});

describe("giới hạn số mẫu và đóng gói WAV theo trần thời lượng", () => {
  it("capChunkToSampleLimit cắt phần vượt trần và báo reachedLimit", () => {
    const first = capChunkToSampleLimit(new Float32Array([1, 2, 3]), 0, 5);
    expect(first.accepted).toEqual(new Float32Array([1, 2, 3]));
    expect(first.totalSamples).toBe(3);
    expect(first.reachedLimit).toBe(false);

    const second = capChunkToSampleLimit(new Float32Array([4, 5, 6, 7]), first.totalSamples, 5);
    expect(second.accepted).toEqual(new Float32Array([4, 5]));
    expect(second.totalSamples).toBe(5);
    expect(second.reachedLimit).toBe(true);

    const third = capChunkToSampleLimit(new Float32Array([8, 9]), second.totalSamples, 5);
    expect(third.accepted.length).toBe(0);
    expect(third.totalSamples).toBe(5);
    expect(third.reachedLimit).toBe(true);
  });

  it("trimSamplesToMaxDuration giữ nguyên khi dưới trần và cắt đúng khi vượt trần", () => {
    const short = new Float32Array(16_000);
    expect(trimSamplesToMaxDuration(short, 16_000, 2)).toBe(short);

    const long = new Float32Array(40_000);
    const trimmed = trimSamplesToMaxDuration(long, 16_000, 2);
    expect(trimmed.length).toBe(32_000);
  });

  it("buildCappedWav cắt mẫu sau resample để WAV không vượt trần thời lượng", () => {
    // 2.2 giây ở 48 kHz với trần 2 giây -> 32_000 mẫu ở 16 kHz (đúng 2.0 giây).
    const source = new Float32Array(48_000 * 2 + 9_600);
    const wav = buildCappedWav(source, 48_000, 16_000, 2);

    expect(wav.sampleCount).toBe(32_000);
    expect(wav.durationSeconds).toBe(2);
    expect(wav.blob.size).toBe(44 + 32_000 * 2);
  });
});

describe("mixToMono", () => {
  it("trộn 2 kênh thành trung bình cộng", () => {
    const left = new Float32Array([0.4, -0.2]);
    const right = new Float32Array([0.2, 0.6]);
    const mono = mixToMono([left, right]);
    expect(mono[0]).toBeCloseTo(0.3, 5);
    expect(mono[1]).toBeCloseTo(0.2, 5);
  });
});
