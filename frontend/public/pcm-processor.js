/** Bộ xử lý AudioWorklet thu các khung PCM mono từ micro trong luồng âm thanh riêng. */
class PcmCaptureProcessor extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) {
      return true;
    }
    const frameCount = input[0].length;
    if (frameCount === 0) {
      return true;
    }

    const mono = new Float32Array(frameCount);
    const channelCount = input.length;
    if (channelCount === 1) {
      mono.set(input[0]);
    } else {
      for (let i = 0; i < frameCount; i += 1) {
        let sum = 0;
        for (let ch = 0; ch < channelCount; ch += 1) {
          sum += input[ch][i];
        }
        mono[i] = sum / channelCount;
      }
    }

    this.port.postMessage(mono, [mono.buffer]);
    return true;
  }
}

registerProcessor("pcm-capture-processor", PcmCaptureProcessor);
