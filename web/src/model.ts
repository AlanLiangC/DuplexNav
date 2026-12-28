import type { Command, Event as WireEvent, Mode, Profile, RunSpec } from './contracts'
export type { Command, Mode, Profile, RunSpec }
export type Page = 'desk' | 'library' | 'history' | 'compare' | 'abotn' | 'go2'
export type Panel = 'conversation' | 'tasks' | 'events'
export type Config = {
  mode: Mode
  profile: Profile
  arc: NonNullable<RunSpec['arc_limit_m']>
  observer: NonNullable<RunSpec['observer']>
  seed: number
}
export type Episode = {
  number: number
  scene: string
  family: string
  instruction: string
  instruction_zh: string | null
  zh_source: 'original' | 'reviewed' | 'model' | null
  preview: 'matched' | 'historical' | 'missing' | 'sdk'
  package_preview?: 'matched' | 'historical' | 'missing'
}
export type Catalog = {
  episodes: Episode[]
  scenes: Record<string, number>
  families: Record<string, number>
  release: string
}
export type Health = {
  protocol: string
  audio_busy?: boolean
  services: Record<string, boolean>
  details: Record<string, string>
  gpus: { index: number; name: string; used_mb: number; total_mb: number; percent: number }[]
  sim_gpus: number[]
  release: string
}
export type Rates = {
  selected: number
  scored: number
  successful: number
  earned: number
  possible: number
  sr: number | null
  score_fraction: number | null
}
export type Run = {
  run_id: string
  opening?: Command | null
  stop_rule?: RunSpec['stop_rule'] | null
  room_search?: boolean
  created: string
  mode: Mode
  profile: Profile
  release: string
  episode_ids: number[]
  seed: number
  arc_limit_m: Config['arc']
  observer: Config['observer']
  status: string
  updated: string
  reason: string | null
  source?: string
  serving?: Record<string, { repo: string; revision: string | null }>
  counts: Record<string, number>
  micro: Partial<Rates>
  macro_sr: number | null
  retry_count: number | null
  managed: boolean
}
export type Summary = {
  number: number
  status: string
  success?: number | null
  earned?: number | null
  possible?: number | null
  reason?: string | null
  steps?: number | null
  replay_match?: boolean
  attempts?: number
}
export type Results = {
  rows: Summary[]
  analysis: {
    micro?: Rates
    macro_sr?: number
    by_scene?: Record<string, Rates>
    by_family?: Record<string, Rates>
    scene_bootstrap_sr_95?: number[]
  }
  workers: { number: number; gpu: number; status: string }[]
  interaction: Record<string, Record<string, number>>
}
export type Task = {
  report_id?: string | null
  review?: string | null
  reference_frames?: string[]
  review_anchor?: string | null
  review_distance_m?: number | null
  id: string
  parent: string | null
  state: string
  stage: number
  stages: string[]
  instruction: string
  resumed: boolean
  relocation: string | null
  resume_anchor: string | null
  evidence: string[]
}
export type Point = [number, number]
export type Prediction = {
  points: [number, number, number][]
  stop: boolean
  latency_ms: number
  visible?: boolean
  pointing?: { apos_px: Point | null; opos_px: Point | null; frame_size: Point; apos_state: string }
}
export type Grid = {
  width: number
  height: number
  step_m: number
  points: Point[]
  remaining: { stage: number; points: Point[] }[]
  start: Point
  current: Point
  detour: boolean
  completed: number[]
  snap_m: number
}
export type Line = {
  role: 'user' | 'assistant'
  report_id?: string
  text: string
  cause?: string
  source?: string
  evidence_ids?: string[]
}
export type Action =
  | 'STOP'
  | {
      kind: string
      parameters: {
        operation?: string
        angle_deg?: number
        points?: [number, number, number][]
        reverse?: boolean
        distance_m?: number
      }
    }
export type RobotState = {
  run_id: string
  epoch: number
  seq: number
  goal_version: number
  session_id: string
  state: string
  reason: string | null
  active_id: string | null
  tasks: Task[]
  monitors: Record<
    string,
    {
      text: string
      observations: string[]
      reported: boolean
      expired?: boolean
      owner?: string
      id?: string
      subject?: string | null
      reported_at?: number | null
      reported_stage?: number | null
      visited?: boolean
    }
  >
  sightings?: Record<string, { confidence: number; details: string; near: boolean; evidence_ids: string[] }>
  decision: number
  submitted: number
  in_flight: null | { action_id: string; version: number }
  last_action: Action | null
  prediction: Prediction | null
  home_anchor: string | null
  resume_anchor: string | null
  step_id: number | null
  decision_step: number | null
  sim_time_s: number | null
  pitch_deg: number | null
  held_since_ms: number | null
  dialogue: Line[]
  grid?: Grid
}
export type Snapshot = {
  run: Run
  number: number
  attempt: number | null
  attempts: number
  state: RobotState | null
  summary: Summary | null
  has_audio?: boolean
  frame_ms: number | null
  server_time_ms: number
  source: string
  models: { inputs?: Record<string, { repo: string; revision: string }> }
}
export type LogEvent = WireEvent & {
  payload: Record<string, unknown> & {
    action?: Action
    text?: string
    answer?: string
    reason?: string
    intent?: string
    status?: string
    stale?: boolean
    step?: number
    tool?: string
    event_id?: string
    phase?: string
    local_pose?: [number, number, number]
    front_surface_m?: number | null
    support_m?: number | null
    local_offset?: [number, number]
    waypoints_left?: number
    distance?: number
    exploratory?: boolean
    reference_step?: number
    inliers?: number
    anchor_match?: boolean
    estimate?: string
    evidence_frame_ids?: string[]
    evidence_ids?: string[]
    source?: string
  }
}
export type Artifact = { name: string; path: string; bytes: number }
export type Notify = (text: string, type?: 'ok' | 'warn' | 'info') => void
export const modes: Record<Mode, string> = {
  duplex_lab: '交互实验',
  home10_eval: '基准评测',
  oracle_debug: '真值调试',
}
export const profiles: Record<Profile, string> = {
  duplex: 'DuplexNav',
  duplex_spatial: 'DuplexNav · 空间',
  lightnav: 'LightNav',
  lightnav_progress: 'LightNav + 进度帧',
  grid: '网格诊断',
}
export const families: Record<string, string> = {
  single: '单目标',
  multi: '多目标',
  instruction_following: '指令跟随',
  backtracking: '回溯',
  abstract: '需求驱动',
  all_region: '全区域',
}
export const components: Record<string, string> = {
  gpu: 'GPU',
  sdk: 'Isaac Sim · G1+',
  nav: 'LightNav-0.5',
  vision: 'Qwen3.8-27B',
  depth: 'MoGe-2 · 单目估计',
  voice: 'AmphionLive',
  recognizer: 'Qwen3-ASR · 中文复核',
}
export const statusText: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  completed: '已结束',
  failed: '异常',
  ended: '已结束',
  aborted: '已中止',
  partial: '部分完成',
  unscored: '未评分',
  unfinished: '未完成',
  pending: '执行中',
  not_run: '未运行',
}
export const motionText: Record<string, string> = {
  RUNNING: '导航中',
  HELD: '已暂停',
  HOLD_PENDING: '等待动作结束',
  IDLE: '等待新任务',
  ENDING: '正在结束',
  STOPPING: '正在停止',
  ENDED: '已结束',
  FAILED: '执行异常',
}
export const reasonText: Record<string, string> = {
  model_stop: '已提交停止动作',
  model_stop_outside_final_region: '停止位置在目标区域外',
  ordered_stages_incomplete: '未按顺序完成所有阶段',
  stall_timeout: '停滞超时',
  fall_fail_roll_pitch: '姿态失稳跌倒',
  fall_fail_root_z_drop: '机身高度骤降',
  hold_expired: '暂停超过时限',
  user_end: '用户结束',
  aborted: '已中止',
  grid_exhausted: '已走完网格路径',
  expired_or_terminal: '状态已变化，请重新发送',
  expired: '命令已过期',
  all_regions_incomplete: '未覆盖全部目标',
  missing_required_objects: '部分目标未到访',
  head_only_timeout: '头部动作超出预算',
  stale_or_duplicate: '结果过期或已提交',
  identity_conflict: '目标特征存在冲突，转向其他区域复查',
  search_exhausted: '已达到搜索上限，未能确认目标',
  localization_uncertain: '暂时无法确认目标位置',
  insufficient_evidence: '证据不足，需要换个角度观察',
  client_closed_without_stop: '运行结束前未提交停止动作',
}
export const commandText: Record<string, string> = {
  text: '自动识别',
  hold: '暂停',
  resume: '继续',
  end: '结束本局',
  cancel: '取消任务',
  interrupt: '临时插入',
  replace: '更改目标',
  append: '追加任务',
  monitor: '沿途观察',
  query: '提问',
  ack: '确认',
  point: '地图点选',
}
export const allEvents: Record<string, string> = {
  'episode.started': '本局启动',
  'policy.ready': '策略已就绪',
  'nav.connected': '导航会话建立',
  'nav.inference': '轨迹推理',
  'nav.prediction': '轨迹已返回',
  'nav.error': '推理异常',
  'geometry.estimate': '局部位置估计',
  'navigation.target': '目标视觉定位',
  'navigation.opening': '检查可通行入口',
  'navigation.frontier': '可通行区域估计',
  'navigation.return': '返程路径检查',
  'observation.decision': '决策帧',
  'observation.keyframe': '记录关键帧',
  'action.submitted': '动作已提交',
  'action.completed': '动作执行反馈',
  'action.rejected': '动作未提交',
  'action.discarded': '过期动作已丢弃',
  'command.received': '收到输入',
  'command.accepted': '命令已确认',
  'command.rejected': '命令被拒绝',
  'dialogue.reply': '助手回复',
  'vision.trigger': '触发视觉观察',
  'vision.result': '视觉证据',
  'vision.requested': '视觉问答',
  'vision.selection': '选取回答依据',
  'motion.hold_requested': '请求暂停',
  'motion.held': '已在边界暂停',
  'motion.hold_expired': '暂停超时',
  'task.activated': '切换任务',
  'task.resumed': '恢复任务',
  'task.relocation': '恢复点检查',
  'task.cancelled': '任务已取消',
  'task.predicted_complete': '阶段预测完成',
  'stage.stop_candidate': '阶段停止候选',
  'stage.stop_deferred': '推迟停止',
  'stage.abandoned': '未确认目标，结束搜索',
  'monitor.reported': '沿途汇报',
  'reference.resolved': '已关联观察目标',
  'reference.registration': '临近画面配准',
  'reference.range': '单目估距',
  'reference.bearing': '回访方向估计',
  'reference.review': '现场复核',
  'reference.unresolved': '需要指定目标',
  'monitor.expired': '观察已到期',
  'instance.observed': '记录物体证据',
  'policy.stats': '会话统计',
  'episode.ended': '本局结束',
  'audio.session.started': '语音会话开始',
  'audio.session.ended': '语音会话结束',
  'audio.speech.begin': '检测到说话',
  'audio.speech.end': '等待整句复核',
  'audio.user.text': '语音转写已确认',
  'audio.voice.dispatched': '语音指令已发送',
  'audio.speech.rejected': '未完成转写',
  'audio.reply.started': '播报已确认的回执',
  'audio.reply.done': '语音生成结束',
  'audio.yield': '用户打断播报',
  'audio.playback.flushed': '已清空未播语音',
  'audio.playback.drained': '播放队列已清空',
  'grid.started': '网格运行开始',
  'grid.reached': '到达标记区',
  'grid.ended': '网格运行结束',
}
export const presets = [1, 235, 288, 341, 365, 370]
export const initialConfig: Config = {
  mode: 'duplex_lab',
  profile: 'duplex',
  arc: 0.55,
  observer: 'hybrid',
  seed: 42,
}
export const pad = (n: number) => String(n).padStart(3, '0')
export const percent = (x?: number | null) =>
  x == null ? '—' : (x * 100).toFixed(2).replace(/(\.\d)0$/, '$1') + '%'
export const ongoing = (r?: Run | null) => !!r && ['running', 'queued'].includes(r.status)
export const duration = (t?: number | null) =>
  t == null ? '—' : new Date(t * 1000).toISOString().slice(t < 3600 ? 14 : 11, 19)
export const localDate = (iso: string) =>
  new Date(iso).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
export const reason = (value?: string | null) => (value ? (reasonText[value] ?? value) : '')
export function describe(action?: Action | null) {
  if (!action) return '等待决策'
  if (action === 'STOP') return '停止'
  const p = action.parameters
  if (p.operation === 'turn')
    return `${(p.angle_deg ?? 0) > 0 ? '左' : '右'}转 ${Math.abs(p.angle_deg ?? 0)}°`
  if (p.operation === 'head_pitch') return `调整俯仰 ${p.angle_deg}°`
  const points = p.points ?? []
  if (!points.length) return p.operation ?? action.kind
  let x0 = 0,
    y0 = 0,
    d = 0
  for (const [x, y] of points) {
    d += Math.hypot(x - x0, y - y0)
    x0 = x
    y0 = y
  }
  return `${p.reverse ? '后退' : '前进'} ${d.toFixed(2)} m`
}
export function missing(h: Health | null, c: Config) {
  if (c.mode === 'oracle_debug') return []
  const needs = ['gpu', 'sdk', 'nav']
  if (c.profile.startsWith('duplex') || c.mode === 'duplex_lab') needs.push('vision')
  if (c.profile === 'duplex_spatial') needs.push('depth')
  return needs.filter((k) => !h?.services[k]).map((k) => components[k])
}
