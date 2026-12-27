// A continuous 16 kHz PCM clock. The input never depends on speaker state.
class DuplexInput extends AudioWorkletProcessor {
  constructor() {
    super()
    this.batch = new Int16Array(1280)
    this.at = 0
    this.phase = 0
    this.sum = 0
    this.total = 0
    this.power = 0
  }
  process(inputs) {
    const samples = inputs[0]?.[0]
    const length = samples?.length ?? 128
    for (let i = 0; i < length; i++) {
      const x = samples ? samples[i] : 0
      this.phase += 16000
      this.sum += x
      this.total++
      if (this.phase >= sampleRate) {
        this.phase -= sampleRate
        const v = this.sum / this.total
        this.sum = 0
        this.total = 0
        this.power += v * v
        this.batch[this.at++] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)))
        if (this.at === 1280) {
          this.port.postMessage({ buffer: this.batch.buffer, level: Math.sqrt(this.power / 1280) }, [
            this.batch.buffer,
          ])
          this.batch = new Int16Array(1280)
          this.at = 0
          this.power = 0
        }
      }
    }
    return true
  }
}
registerProcessor('duplex-input', DuplexInput)
