import type { Page } from '@playwright/test'

/* Only the capture device is replaced. Sound is resampled by the browser,
   chunked by the production AudioWorklet and delivered on the live socket.
   The server never receives the fixture text or expected command. */
type Mic = {
  play: (b64: string) => Promise<void>
  sent: number
  boundaries: Record<string, number>
  events: {
    kind: string
    frame: number
    client_ms: number
    name?: string
    after?: number
    sha256?: string
  }[]
  inputs: number
  outputs: number
  partials: number
  feedback: { type: string; heard?: boolean; dropped_ms?: number; played_ms?: number }[]
}
declare global {
  interface Window {
    testMic: Mic
  }
}

export async function device(page: Page) {
  await page.addInitScript(() => {
    const live: Mic = {
      sent: 0,
      boundaries: {},
      events: [],
      inputs: 0,
      outputs: 0,
      partials: 0,
      feedback: [],
      play: async () => {
        throw Error('Microphone not ready')
      },
    }
    window.testMic = live
    const WebSock = window.WebSocket
    window.WebSocket = class extends WebSock {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        if (this.url.endsWith('/events')) {
          this.addEventListener('message', (e) => {
            if (typeof e.data !== 'string') return
            const m = JSON.parse(e.data)
            if (m.type !== 'events') return
            for (const item of m.events) {
              if (item.kind === 'action.submitted') live.boundaries[item.seq] ??= performance.now()
            }
          })
        }
        if (this.url.endsWith('/audio'))
          this.addEventListener('message', (e) => {
            if (typeof e.data === 'string') {
              const m = JSON.parse(e.data)
              if (m.type === 'user.text' && !m.final) live.partials++
              if (
                ['error', 'speech.begin', 'speech.rejected', 'queued', 'reply.text', 'audio.end'].includes(
                  m.type,
                ) ||
                (m.type === 'user.text' && m.final)
              ) {
                live.events.push({ kind: m.type, client_ms: performance.now(), frame: live.sent, ...m })
              }
            } else live.inputs += e.data.byteLength / 2
          })
      }
      send(data: string | ArrayBufferLike | Blob | ArrayBufferView) {
        if (this.url.endsWith('/audio')) {
          if (typeof data === 'string') {
            const m = JSON.parse(data)
            if (m.type.startsWith('playback.')) live.feedback.push(m)
          } else live.sent++
        }
        super.send(data)
      }
    }
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => {
        const source = new AudioContext({ sampleRate: 48000 })
        const destination = source.createMediaStreamDestination()
        const silence = source.createConstantSource()
        silence.offset.value = 0
        silence.connect(destination)
        silence.start()
        await source.resume()
        const playback = AudioBufferSourceNode.prototype.start
        AudioBufferSourceNode.prototype.start = function (...args) {
          if (this.context !== source) live.outputs += this.buffer?.length || 0
          return playback.apply(this, args)
        }
        live.play = async (b64) => {
          const sound = source.createBufferSource()
          const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
          sound.buffer = await source.decodeAudioData(bytes.buffer)
          sound.connect(destination)
          sound.start()
        }
        return destination.stream
      },
    })
  })
}
