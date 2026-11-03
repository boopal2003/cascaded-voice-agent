// Silero VAD v5 in the browser (onnxruntime-web, loaded from CDN in the HTML).
// Gives a speech probability (0..1) for every 512-sample (32 ms) frame of 16 kHz mono audio.
// Unlike a loudness check it recognises human speech, so fans / traffic / room noise stay low.
const SILERO_CFG = {
  ortBase: "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.1/dist/",
  model: "https://cdn.jsdelivr.net/npm/@ricky0123/vad-web@0.0.22/dist/silero_vad_v5.onnx",
  frame: 512, // samples per inference at 16 kHz (v5)
};

class SileroVAD {
  static async load() {
    if (!window.ort) throw new Error("onnxruntime-web not loaded");
    ort.env.wasm.wasmPaths = SILERO_CFG.ortBase;
    ort.env.wasm.numThreads = 1; // threads need cross-origin isolation; 1 thread is plenty for 32 ms frames
    const session = await ort.InferenceSession.create(SILERO_CFG.model);
    return new SileroVAD(session);
  }

  constructor(session) {
    this.session = session;
    this.sr = new ort.Tensor("int64", BigInt64Array.from([16000n]), []);
    this.reset();
  }

  reset() {
    this.state = new ort.Tensor("float32", new Float32Array(2 * 1 * 128), [2, 1, 128]);
    this.carry = new Float32Array(0); // samples left over from the previous chunk
  }

  // int16 PCM chunk (any length) -> speech probability for each complete 32 ms frame
  async probs(int16Buffer) {
    const pcm = new Int16Array(int16Buffer);
    const all = new Float32Array(this.carry.length + pcm.length);
    all.set(this.carry);
    for (let i = 0; i < pcm.length; i++) all[this.carry.length + i] = pcm[i] / 32768;
    const out = [];
    let off = 0;
    for (; off + SILERO_CFG.frame <= all.length; off += SILERO_CFG.frame) {
      const input = new ort.Tensor("float32", all.slice(off, off + SILERO_CFG.frame), [1, SILERO_CFG.frame]);
      const r = await this.session.run({ input, state: this.state, sr: this.sr });
      this.state = r.stateN;
      out.push(r.output.data[0]);
    }
    this.carry = all.slice(off);
    return out;
  }
}
window.SileroVAD = SileroVAD;
