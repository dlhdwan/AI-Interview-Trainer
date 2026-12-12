import { STT_MAX_DURATION_SECONDS, WAV_TARGET_SAMPLE_RATE } from "../config/limits";
import {
  buildCappedWav,
  capChunkToSampleLimit,
  concatFloat32Arrays,
  mixToMono,
} from "./wav";

export type RecorderErrorCode =
  | "permission_denied"
  | "not_supported"
  | "device_unavailable"
  | "not_recording";

/** Lỗi có mã rõ ràng khi khởi tạo hoặc dừng ghi âm. */
export class RecorderError extends Error {
  readonly code: RecorderErrorCode;

  constructor(code: RecorderErrorCode, message: string) {
    super(message);
    this.name = "RecorderError";
    this.code = code;
  }
}

export interface RecordedAudio {
  blob: Blob;
  durationSeconds: number;
}

export interface StartRecordingOptions {
  maxDurationSeconds?: number;
  onMaxDurationReached?: () => void;
}

interface LegacyAudioWindow extends Window {
  webkitAudioContext?: typeof AudioContext;
}

function getAudioContextConstructor(): typeof AudioContext | null {
  if (typeof window === "undefined") {
    return null;
  }
  if (typeof window.AudioContext === "function") {
    return window.AudioContext;
  }
  const legacy = window as LegacyAudioWindow;
  return typeof legacy.webkitAudioContext === "function" ? legacy.webkitAudioContext : null;
}

function stopMediaStream(stream: MediaStream): void {
  for (const track of stream.getTracks()) {
    track.stop();
  }
}

async function closeAudioContext(context: AudioContext): Promise<void> {
  try {
    await context.close();
  } catch {
    // Bỏ qua nếu AudioContext đã đóng từ trước.
  }
}

/** Bộ ghi âm giữ toàn bộ PCM trong RAM và trả WAV PCM 16-bit mono 16 kHz khi dừng. */
export class AudioRecorder {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private processorNode: ScriptProcessorNode | null = null;
  private silentGain: GainNode | null = null;
  private chunks: Float32Array[] = [];
  private active = false;
  private starting = false;
  private startToken = 0;
  private totalSamples = 0;
  private maxSourceSamples = Number.POSITIVE_INFINITY;
  private maxDurationSeconds = STT_MAX_DURATION_SECONDS;
  private limitTriggered = false;
  private onMaxDurationReached: (() => void) | null = null;

  private smoothedLevel = 0;

  /** Độ lớn tiếng nói gần nhất (0–1), để sóng trên màn hình chạy theo giọng thật. */
  get level(): number {
    return this.active ? Math.min(1, this.smoothedLevel * 7) : 0;
  }

  get isRecording(): boolean {
    return this.active;
  }

  get isStarting(): boolean {
    return this.starting;
  }

  async start(options?: StartRecordingOptions): Promise<boolean> {
    if (this.active || this.starting) {
      return false;
    }
    const AudioCtx = getAudioContextConstructor();
    if (!navigator.mediaDevices?.getUserMedia || !AudioCtx) {
      throw new RecorderError(
        "not_supported",
        "Trình duyệt không hỗ trợ ghi âm trực tiếp. Hãy chuyển sang trả lời bằng văn bản.",
      );
    }

    this.starting = true;
    const token = ++this.startToken;
    let context: AudioContext | null = null;
    let stream: MediaStream | null = null;

    try {
      // Tạo AudioContext đồng bộ trong ngữ cảnh thao tác bấm nút (bắt buộc cho Safari) trước await getUserMedia.
      context = new AudioCtx();
      this.context = context;
      const earlyResume =
        context.state === "suspended" ? context.resume().catch(() => undefined) : null;

      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
          },
        });
      } catch (err) {
        if (token !== this.startToken) {
          await closeAudioContext(context);
          return false;
        }
        const name = err instanceof DOMException ? err.name : "";
        if (
          name === "NotAllowedError" ||
          name === "PermissionDeniedError" ||
          name === "SecurityError"
        ) {
          throw new RecorderError(
            "permission_denied",
            "Trình duyệt chưa được cấp quyền micro. Bạn có thể cấp quyền hoặc trả lời bằng văn bản.",
          );
        }
        throw new RecorderError(
          "device_unavailable",
          "Không tìm thấy thiết bị micro khả dụng. Hãy kiểm tra lại micro hoặc trả lời bằng văn bản.",
        );
      }

      if (token !== this.startToken) {
        stopMediaStream(stream);
        await closeAudioContext(context);
        return false;
      }

      this.stream = stream;
      if (earlyResume) {
        await earlyResume;
        if (token !== this.startToken) {
          stopMediaStream(stream);
          await closeAudioContext(context);
          return false;
        }
      }
      if (context.state === "suspended") {
        await context.resume();
        if (token !== this.startToken) {
          stopMediaStream(stream);
          await closeAudioContext(context);
          return false;
        }
      }

      const maxDurationSeconds = options?.maxDurationSeconds ?? STT_MAX_DURATION_SECONDS;
      this.maxDurationSeconds = maxDurationSeconds;
      this.maxSourceSamples = Math.floor(context.sampleRate * maxDurationSeconds);
      this.chunks = [];
      this.totalSamples = 0;
      this.limitTriggered = false;
      this.onMaxDurationReached = options?.onMaxDurationReached ?? null;

      this.source = context.createMediaStreamSource(stream);
      this.silentGain = context.createGain();
      this.silentGain.gain.value = 0;

      const workletAttached = await this.tryAttachWorklet(context, token);
      if (token !== this.startToken) {
        stopMediaStream(stream);
        await closeAudioContext(context);
        return false;
      }
      if (!workletAttached) {
        this.attachScriptProcessor(context);
      }

      this.silentGain.connect(context.destination);
      this.starting = false;
      this.active = true;
      return true;
    } catch (err) {
      if (token === this.startToken) {
        this.starting = false;
        this.active = false;
        this.onMaxDurationReached = null;
        await this.cleanupResources();
        if (stream) {
          stopMediaStream(stream);
        }
        if (context) {
          await closeAudioContext(context);
        }
        if (err instanceof RecorderError) {
          throw err;
        }
        throw new RecorderError(
          "device_unavailable",
          "Không thể khởi động thiết bị micro. Hãy thử lại hoặc trả lời bằng văn bản.",
        );
      }
      if (stream) {
        stopMediaStream(stream);
      }
      if (context) {
        await closeAudioContext(context);
      }
      return false;
    }
  }

  private pushChunk(chunk: Float32Array): void {
    if (!this.active || this.limitTriggered) {
      return;
    }
    this.updateLevel(chunk);
    const result = capChunkToSampleLimit(chunk, this.totalSamples, this.maxSourceSamples);
    if (result.accepted.length > 0) {
      this.chunks.push(result.accepted);
      this.totalSamples = result.totalSamples;
    }
    if (result.reachedLimit && !this.limitTriggered) {
      this.limitTriggered = true;
      const callback = this.onMaxDurationReached;
      if (callback) {
        queueMicrotask(() => callback());
      }
    }
  }

  private updateLevel(chunk: Float32Array): void {
    if (chunk.length === 0) {
      return;
    }
    let sum = 0;
    for (const sample of chunk) {
      sum += sample * sample;
    }
    const rms = Math.sqrt(sum / chunk.length);
    // Tụt dần trong khoảng 0,25 giây để sóng không giật theo từng gói âm thanh nhỏ.
    const decay = Math.exp(-chunk.length / ((this.context?.sampleRate ?? 48_000) * 0.25));
    this.smoothedLevel = Math.max(rms, this.smoothedLevel * decay);
  }

  private async tryAttachWorklet(context: AudioContext, token: number): Promise<boolean> {
    if (!context.audioWorklet || !this.source || !this.silentGain) {
      return false;
    }
    try {
      await context.audioWorklet.addModule("/pcm-processor.js");
      if (token !== this.startToken || !this.source || !this.silentGain) {
        return false;
      }
      const node = new AudioWorkletNode(context, "pcm-capture-processor");
      node.port.onmessage = (event: MessageEvent<Float32Array>) => {
        if (this.active && event.data instanceof Float32Array) {
          this.pushChunk(event.data);
        }
      };
      this.source.connect(node);
      node.connect(this.silentGain);
      this.workletNode = node;
      return true;
    } catch {
      return false;
    }
  }

  private attachScriptProcessor(context: AudioContext): void {
    if (!this.source || !this.silentGain) {
      return;
    }
    const processor = context.createScriptProcessor(4096, 1, 1);
    processor.onaudioprocess = (event: AudioProcessingEvent) => {
      if (!this.active) {
        return;
      }
      const channels: Float32Array[] = [];
      for (let ch = 0; ch < event.inputBuffer.numberOfChannels; ch += 1) {
        channels.push(event.inputBuffer.getChannelData(ch));
      }
      this.pushChunk(mixToMono(channels));
    };
    this.source.connect(processor);
    processor.connect(this.silentGain);
    this.processorNode = processor;
  }

  async stop(): Promise<RecordedAudio> {
    if (!this.active || !this.context) {
      throw new RecorderError("not_recording", "Chưa bắt đầu ghi âm.");
    }

    this.active = false;
    this.starting = false;
    this.onMaxDurationReached = null;
    const sourceSampleRate = this.context.sampleRate;
    const maxDurationSeconds = this.maxDurationSeconds;
    const merged = concatFloat32Arrays(this.chunks);
    await this.cleanupResources();

    const { blob, durationSeconds } = buildCappedWav(
      merged,
      sourceSampleRate,
      WAV_TARGET_SAMPLE_RATE,
      maxDurationSeconds,
    );

    return { blob, durationSeconds };
  }

  async cancel(): Promise<void> {
    this.startToken += 1;
    this.active = false;
    this.starting = false;
    this.onMaxDurationReached = null;
    await this.cleanupResources();
  }

  private async cleanupResources(): Promise<void> {
    if (this.workletNode) {
      this.workletNode.port.onmessage = null;
      this.workletNode.disconnect();
      this.workletNode = null;
    }
    if (this.processorNode) {
      this.processorNode.onaudioprocess = null;
      this.processorNode.disconnect();
      this.processorNode = null;
    }
    if (this.source) {
      this.source.disconnect();
      this.source = null;
    }
    if (this.silentGain) {
      this.silentGain.disconnect();
      this.silentGain = null;
    }
    if (this.stream) {
      stopMediaStream(this.stream);
      this.stream = null;
    }
    if (this.context) {
      const ctx = this.context;
      this.context = null;
      await closeAudioContext(ctx);
    }
    this.chunks = [];
    this.totalSamples = 0;
    this.smoothedLevel = 0;
    this.limitTriggered = false;
  }
}
