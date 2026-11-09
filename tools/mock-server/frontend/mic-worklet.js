class PcmFrameProcessor extends AudioWorkletProcessor {
  constructor({ processorOptions }) {
    super();
    this.frame = new ArrayBuffer(processorOptions.frameSamples * 2);
    this.view = new DataView(this.frame);
    this.offset = 0;
    this.finished = false;
    this.port.onmessage = () => {
      // 새 버퍼는 0으로 채워져 있어 마지막 프레임의 남은 부분을 그대로 보낸다.
      if (this.offset > 0) this.sendFrame();
      this.finished = true;
      this.port.postMessage(null);
    };
  }

  sendFrame() {
    const frameBytes = this.frame.byteLength;
    this.port.postMessage(this.frame, [this.frame]);
    this.frame = new ArrayBuffer(frameBytes);
    this.view = new DataView(this.frame);
    this.offset = 0;
  }

  process(inputs) {
    if (this.finished) return false;
    for (const sample of inputs[0][0] ?? []) {
      const clamped = Math.max(-1, Math.min(1, sample));
      this.view.setInt16(this.offset, Math.round(clamped * (clamped < 0 ? 32768 : 32767)), true);
      this.offset += 2;
      if (this.offset === this.frame.byteLength) this.sendFrame();
    }
    return true;
  }
}

registerProcessor('pcm-frame', PcmFrameProcessor);
