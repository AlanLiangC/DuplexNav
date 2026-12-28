'use strict'
const $ = (id) => document.getElementById(id)
const key = location.hash.slice(1)
if (key) history.replaceState(null, '', '/')
let phase = 'boot',
  running = false,
  auto = false,
  initialized = false
const idle = () => phase === 'idle' || phase === 'error'
async function api(op, body = {}) {
  const r = await fetch('/portal-api/' + op, {
    method: 'POST',
    headers: { 'X-Duplex-Portal': '1', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    cache: 'no-store',
  })
  const data = await r.json()
  if (!r.ok) throw new Error(data.error || '本机服务拒绝请求，请重新打开入口。')
  return data
}
function node(id, label, ok, wait = false) {
  const n = $(id + 'Node')
  n.className = ok ? 'ok' : wait ? 'wait' : ''
  n.querySelector('em').textContent = label
}
function render(s) {
  phase = s.phase
  const paired = ['ready', 'waiting'].includes(phase)
  const online = paired || phase === 'pair' || phase === 'robot'
  if (!initialized || !idle()) {
    let prefs = {}
    try {
      prefs = JSON.parse(localStorage.getItem('go2-hosts') || '{}')
    } catch {}
    for (const id of ['gpu', 'robot']) $(id).value = idle() ? prefs[id] || s[id] : s[id]
    if (!initialized && prefs.forward) $('forward').value = prefs.forward
    initialized = true
  }
  $('local').className = 'ok'
  $('inputs').disabled = $('forward').disabled = !idle()
  $('stop').hidden = idle()
  $('stop').disabled = phase === 'closing'
  $('go').disabled = !(idle() || phase === 'ready')
  $('go').querySelector('span').textContent =
    phase === 'ready' ? '进入导航' : idle() ? '连接并进入导航' : '连接中…'
  $('settings').hidden = phase !== 'ready' || s.avoidance !== 'off' || s.busy
  if ($('settings').hidden) $('settings').open = false
  $('message').textContent = phase === 'idle' ? '等待连接' : s.message
  $('message').className = (paired && !!s.block) || phase === 'error' ? 'warn' : ''
  $('stats').textContent = paired
    ? '实机控制 · ' +
      (s.fps || 0) +
      ' 帧/秒 · 往返 ' +
      (s.rtt ?? '—') +
      ' ms' +
      ' · 避障' +
      ({ off: '关闭', on: '开启' }[s.avoidance] || '待确认')
    : phase === 'error' && s.route
      ? s.route
      : '密码仅用于本次 SSH 登录，不保存到磁盘。'
  node('gpu', online ? 'LightNav 在线' : phase === 'gpu' ? '验证中' : '待连接', online, phase === 'gpu')
  node(
    'mac',
    online
      ? (s.dedicated ? '独立 SSH 隧道' : s.reuse ? '已复用 7861' : '已建立 7861')
      : s.port ? '已检测到 7861' : '等待转发',
    online || s.port,
  )
  node(
    'robot',
    paired ? '实机已配对' : phase === 'pair' ? '配对中' : phase === 'robot' ? '连接中' : '待连接',
    paired,
    online,
  )
  $('left').classList.toggle('on', online)
  $('right').classList.toggle('on', paired)
  if (idle()) auto = false
}
async function enter() {
  auto = false
  const reply = await api('enter')
  location.assign(reply.url)
}
async function perform(op) {
  if (running) return
  running = true
  try {
    if (op === 'init' && key) await api('unlock', { key })
    if (op === 'connect') {
      const fields = {
        gpu: $('gpu').value.trim(),
        robot: $('robot').value.trim(),
        forward: $('forward').value,
      }
      const payload = {
        ...fields,
        gpuPassword: $('gpuPassword').value,
        robotPassword: $('robotPassword').value,
      }
      $('gpuPassword').value = $('robotPassword').value = ''
      const s = await api('connect', payload)
      try {
        localStorage.setItem('go2-hosts', JSON.stringify(fields))
      } catch {}
      render(s)
      auto = true
    } else if (op === 'enter') {
      await enter()
    } else {
      if (op === 'enable-avoidance') {
        auto = false
        await api('enable-avoidance', { confirm: true })
      } else if (op === 'disconnect') {
        auto = false
        await api('disconnect')
      }
      render(await api('state'))
      if (phase === 'ready' && auto && !document.hidden) await enter()
    }
  } catch (err) {
    auto = false
    $('message').textContent =
      err instanceof TypeError ? '本机服务已断开，请重新双击 Go2.command。' : err.message
    $('message').className = 'warn'
    $('local').className = ''
    if (op === 'poll' && !idle()) $('go').disabled = true
  } finally {
    running = false
  }
}
$('form').addEventListener('submit', (e) => {
  e.preventDefault()
  if ($('go').disabled) return
  perform(idle() ? 'connect' : 'enter')
})
$('avoidance').onclick = () => {
  if (!running && window.confirm('确定要开启机身避障吗？请先确认 Go2 静止。此操作不会启动导航。')) {
    perform('enable-avoidance')
  }
}
$('stop').onclick = () => perform('disconnect')
document.addEventListener('visibilitychange', () => {
  if (document.hidden) auto = false
})
perform('init').then(() => setInterval(() => perform('poll'), 1000))
