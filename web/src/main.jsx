import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, AlertTriangle, ArrowDownToLine, ArrowDownRight, ArrowRight, ArrowUpRight, BarChart3, CalendarDays,
  ChevronDown, ChevronRight, ClipboardList, Clock3, Database, GitFork, LayoutDashboard, MapPin, ParkingSquare,
  Radio, Sparkles, Upload, Users,
} from 'lucide-react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import './styles.css'

const NAV = [
  ['overview', '오늘 운영', LayoutDashboard], ['forecast', '혼잡 일정', CalendarDays],
  ['operations', '인력·차량 배치', Users], ['reports', '운영 보고서', ClipboardList],
  ['uploads', '자료 추가', Upload],
]
const ANALYSIS_NAV = [['factors', '혼잡 원인', GitFork], ['evaluation', '예측 검증', BarChart3], ['data', '데이터 출처', Database]]
const TITLES = Object.fromEntries([...NAV, ...ANALYSIS_NAV].map(([key, title]) => [key, title]))
const SUBTITLES = {
  overview: '출입구 상황과 공연 일정을 확인하고 다음 대응을 준비하세요.',
  forecast: '혼잡이 예상되는 날짜와 출입구를 확인하세요.',
  factors: '공연과 날씨 등 혼잡 예측에 영향을 준 조건을 확인하세요.',
  evaluation: '주차 예측을 실제 기록과 비교한 결과입니다.',
  operations: '공연 일정과 혼잡 전망으로 계산한 날짜별 운영안입니다.',
  reports: '입출차 기록과 행사 대비 계획을 확인하세요.',
  uploads: '새 공연 일정과 입출차 기록을 등록하면 예측에 반영됩니다.',
  data: '주차·공연·날씨 데이터의 출처와 범위를 확인하세요.',
}
// 배포판: 실제 데이터로 미리 계산한 API 응답을 static-api/에 둔다. LIVE_API면 먼저 온라인 서버(/api)에 묻고,
// 서버가 응답하지 않을 때부터 미리 계산한 결과를 쓴다(offline). 재계산·등록은 서버가 있을 때만 된다.
const STATIC = import.meta.env.VITE_STATIC === '1'
const LIVE_API = import.meta.env.VITE_LIVE_API === '1'
let apiDown = false
const offline = () => STATIC && (!LIVE_API || apiDown)
const STATIC_NOW = import.meta.env.VITE_STATIC_NOW || ''
const listEnv = value => (value || '').split(',').filter(Boolean)
const STATIC_DATES = listEnv(import.meta.env.VITE_STATIC_DATES)
const STATIC_BACKTEST = listEnv(import.meta.env.VITE_STATIC_BACKTEST)
const STATIC_REPORT_DATES = listEnv(import.meta.env.VITE_STATIC_REPORT_DATES)
const STATIC_NOTICE = '배포판에서는 조건을 바꿔 다시 계산하거나 자료를 등록할 수 없습니다. 저장소 README의 실행 방법으로 로컬에서 이용하세요.'
const STATIC_MISSING = '배포판에 이 조건의 결과가 들어 있지 않습니다. 다른 날짜나 조건을 선택하세요.'
const LABEL = { entries: '입차', exits: '출차', remaining: '잔류 차량', percent: '점유율' }
const TARGET_SHORT = { entries: '입차', exits: '출차', remaining: '잔류' }
const METHODS = { recommended: '평가 결과로 선택', ai: 'AI 모델', previous_day: '전일 기준', previous_week: '전주 기준' }
const number = value => value == null || Number.isNaN(value) ? '—' : new Intl.NumberFormat('ko-KR').format(value)
const time = value => value?.slice(11, 16) || '—'
const dateAndTime = value => value ? `${value.slice(5, 10).replace('-', '/')} ${time(value)}` : '—'
const realDay = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
// 배포판의 '오늘'은 접속한 날이다. 미리 계산한 범위(발행일부터)를 벗어나면 가장 가까운 끝 날짜를 쓴다.
const STATIC_ISSUED = STATIC_NOW.slice(0, 10)
const STATIC_LAST = STATIC_DATES.filter(day => day >= STATIC_ISSUED).at(-1) || STATIC_ISSUED
const staticToday = () => {
  const day = realDay()
  return day < STATIC_ISSUED ? STATIC_ISSUED : day > STATIC_LAST ? STATIC_LAST : day
}
const isoDay = () => offline() ? staticToday() : realDay()
const addDay = (date, offset) => {
  const result = new Date(date + 'T00:00:00Z')
  result.setUTCDate(result.getUTCDate() + offset)
  return result.toISOString().slice(0, 10)
}
const weekdayName = date => '일월화수목금토'[new Date(date + 'T00:00:00Z').getUTCDay()]
const params = values => new URLSearchParams(values).toString()
const tone = (percent, thresholds = { busy: 85, full: 100 }) => percent == null ? '' : percent >= thresholds.full ? 'full' : percent >= thresholds.busy ? 'busy' : percent >= 60 ? 'watch' : 'ok'
const windowText = windows => windows?.length
  ? windows.map(item => `${time(item.start)}~${item.end ? time(item.end) : '이후'}`).join(', ') : '—'
const gateLevel = (percent, thresholds) => percent == null ? '확인 대기'
  : percent >= thresholds.full ? '만차 예상' : percent >= thresholds.busy ? '혼잡 예상' : '보통'
const slotAt = timestamp => {
  if (!timestamp) return undefined
  const [hour, minute] = time(timestamp).split(':').map(Number)
  return hour * 4 + Math.floor(minute / 15)
}
const seoulStamp = () => offline() && staticToday() !== realDay() ? `${staticToday()}T00:00:00+09:00` : new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}).format(new Date()).replace(' ', 'T') + ':00+09:00'
const workDate = day => `${Number(day.slice(5, 7))}월 ${Number(day.slice(8))}일 (${weekdayName(day)})`
const clockRange = (start, end) => end
  ? `${time(start)}~${start.slice(0, 10) === end.slice(0, 10) ? time(end) : dateAndTime(end)}`
  : `${time(start)} 이후`
const peakWindow = (gate, key) => gate[key]?.find(window => window.start <= gate.peak_time
  && (!window.end || gate.peak_time < window.end))
// 날짜 등급: 혼잡·만차는 일반 예측, '혼잡 가능'·'만차 가능'은 상위 80% 예측(일반 예측은 공연 피크를 낮게 잡는다)이 기준을 넘는 날
const levelClass = level => level === '만차' ? 'full' : level === '혼잡' ? 'busy' : level?.endsWith('가능') ? 'watch' : 'ok'
const levelLabel = row => row.level === '보통' ? '보통' : `${row.worst.gate} ${row.level}${row.level.endsWith('가능') ? '' : ' 예상'}`
const RISK_NOTE = '혼잡 가능: 일반 예측은 혼잡 기준 아래지만, 공연일·가을 주말 피크 과소 예측을 감안한 상위 80% 예측이 수용 대수의 80%를 넘는 시간대'
// 정적 응답 파일 이름: 요청 경로와 정렬한 조건(갱신용 revision·reload 제외)을 base64url로 바꾼다.
// 조합이 많은 요청은 일부 조건을 한 파일에 묶는다 (deploy/build_static.py와 같은 규칙).
const STATIC_BUNDLES = { '/api/explain': ['slot'], '/api/backtest': ['gate', 'target', 'horizon'] }
const STATIC_IGNORED = ['revision', 'reload']
const sortedPairs = entries => [...entries].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([key, value]) => `${key}=${value}`).join('&')
const base64url = text => btoa(String.fromCharCode(...new TextEncoder().encode(text))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
function staticTarget(url) {
  const parsed = new URL(url, location.origin)
  const entries = [...parsed.searchParams].filter(([key]) => !STATIC_IGNORED.includes(key))
  const split = STATIC_BUNDLES[parsed.pathname] ?? []
  const main = entries.filter(([key]) => !split.includes(key))
  const key = parsed.pathname + (main.length ? '?' + sortedPairs(main) : '')
  return { file: `/static-api/${base64url(key)}`, part: split.length ? sortedPairs(entries.filter(([key]) => split.includes(key))) : null }
}
const staticBundles = new Map()
async function staticRequest(url, signal) {
  const { file, part } = staticTarget(url)
  let pending = part ? staticBundles.get(file) : null
  if (!pending) {
    pending = fetch(file + '.json', part ? {} : { signal }).then(res => res.ok ? res.json() : null)
    if (part) staticBundles.set(file, pending)
  }
  const data = await pending
  // 상태 응답의 '오늘'은 생성일이므로 접속한 날로 바꾼다.
  const value = part ? data?.[part] : url.startsWith('/api/status') && data ? { ...data, today: staticToday() } : data
  if (value == null) throw new Error(STATIC_MISSING)
  return value
}
const apiHref = url => offline() ? staticTarget(url).file + '.csv' : url

async function serverRequest(url, signal, body, method) {
  const res = await fetch(url, body
    ? { signal, method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
    : { signal })
  const data = await res.json().catch(() => null)
  if (res.ok && data) return data
  const error = new Error(Array.isArray(data?.detail)
    ? data.detail.map(item => item.msg.replace('Value error, ', '')).join(' ')
    : data?.detail || '서버 응답을 확인할 수 없습니다.')
  error.unreachable = !data || res.status >= 500
  throw error
}

async function request(url, signal, body, method = 'POST') {
  if (offline()) {
    if (body) throw new Error(STATIC_NOTICE)
    return staticRequest(url, signal)
  }
  if (!STATIC) return serverRequest(url, signal, body, method)
  // 연결판: 서버가 응답하지 않으면(연결 실패·서버 오류·60초 초과) 이후로는 미리 계산한 결과를 쓴다.
  const attempt = new AbortController()
  const stop = () => attempt.abort()
  signal?.addEventListener('abort', stop)
  const timer = setTimeout(stop, 60_000)
  try {
    return await serverRequest(url, attempt.signal, body, method)
  } catch (error) {
    if (signal?.aborted || !(error.unreachable || error.name === 'AbortError' || error instanceof TypeError)) throw error
    apiDown = true
    window.dispatchEvent(new Event('api-fallback'))
    if (body) throw new Error(STATIC_NOTICE)
    return staticRequest(url, signal)
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', stop)
  }
}

function useRequest(url) {
  const [state, setState] = useState({ loading: true })
  useEffect(() => {
    if (!url) return
    const controller = new AbortController()
    setState(old => ({ ...old, loading: true, error: undefined }))
    request(url, controller.signal)
      .then(data => { if (!controller.signal.aborted) setState({ data, loading: false }) })
      .catch(error => { if (!controller.signal.aborted) setState({ error: error.message }) })
    return () => controller.abort()
  }, [url])
  return state
}

function Notice({ children, danger }) {
  return <div className={`notice ${danger ? 'danger' : ''}`} role={danger ? 'alert' : undefined}>{children}</div>
}

function Card({ title, detail, action, children, extra = '' }) {
  return <section className={`card ${extra}`}>
    {title && <header className="card-header"><div><h2>{title}</h2>{detail && <p>{detail}</p>}</div>{action}</header>}
    {children}
  </section>
}

function Disclosure({ title, children, lazy = false, extra = '' }) {
  const [open, setOpen] = useState(false)
  return <details className={`disclosure ${extra}`} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><span>{title}</span><ChevronDown size={17} aria-hidden="true" /></summary>
    {(!lazy || open) && <div className="disclosure-body">{children}</div>}
  </details>
}

function Input({ label, children }) {
  return <label className="input"><span>{label}</span>{children}</label>
}

// 배포판에서는 미리 계산한 날짜만 고를 수 있다.
function DateField({ value, set, options = STATIC_DATES, label }) {
  if (offline() && options.length) {
    return <select aria-label={label} value={options.includes(value) ? value : ''} onChange={event => set(event.target.value)}>
      {!options.includes(value) && <option value="" disabled>{value}</option>}
      {options.map(day => <option key={day} value={day}>{day} ({weekdayName(day)})</option>)}
    </select>
  }
  return <input aria-label={label} type="date" value={value} onChange={event => event.target.value && set(event.target.value)} />
}

function TargetSelect({ value, set }) {
  return <select value={value} onChange={event => set(event.target.value)}>
    {['entries', 'exits', 'remaining'].map(key => <option key={key} value={key}>{LABEL[key]}</option>)}
  </select>
}

function GateSelect({ gates, value, set, all = true }) {
  return <select value={value} onChange={event => set(event.target.value)}>
    {all && <option value="all">전체 출입구</option>}
    {gates.map(gate => <option key={gate}>{gate}</option>)}
  </select>
}

function TimeSelect({ value, set }) {
  return <select value={value} onChange={event => set(Number(event.target.value))}>
    {Array.from({ length: 96 }, (_, slot) => {
      const label = [Math.floor(slot / 4), (slot % 4) * 15].map(part => String(part).padStart(2, '0')).join(':')
      return <option key={slot} value={slot}>{label}</option>
    })}
  </select>
}

function Switch({ options, value, set, label }) {
  return <div className="switch" aria-label={label}>
    {Object.entries(options).map(([key, name]) => <button key={key} type="button" aria-pressed={value === key} onClick={() => set(key)}>{name}</button>)}
  </div>
}

function Chip({ percent, thresholds, children }) {
  return <span className={`chip ${tone(percent, thresholds)}`}>{children ?? (percent == null ? '—' : `${number(Math.round(percent))}%`)}</span>
}

function Stat({ icon: Icon, label, value, unit = '대', detail, tone: color = '' }) {
  return <div className="stat card">
    <div className="stat-top"><span>{label}</span><span className={`stat-icon ${color}`}><Icon size={18} /></span></div>
    <strong>{typeof value === 'string' ? value : number(value)} {value != null && unit && <small>{unit}</small>}</strong>
    <p>{detail}</p>
  </div>
}

const axisTick = { fontSize: 11, fill: '#64748b' }

function Trend({ rows, field = 'remaining', interval, dual = false, holdout = false, showAi = true, height = 288, range = 1, thresholds }) {
  const labels = { ...LABEL, baseline: '조치 없음', scenario: '선택 운영안', actual: '관측값', recommended: '선택 예측', ai: 'AI 예측' }
  const unit = field === 'percent' ? '%' : '대'
  const axes = <>
    <CartesianGrid vertical={false} stroke="#e8eef5" strokeDasharray="4 4" />
    <XAxis dataKey="time" tickFormatter={range > 1 ? dateAndTime : time} tickLine={false} axisLine={false} tick={axisTick} minTickGap={range > 1 ? 43 : 27} />
    <YAxis tickLine={false} axisLine={false} tick={axisTick} width={46} allowDecimals={false} />
    <Tooltip labelFormatter={dateAndTime} formatter={(value, key) => [`${number(value)}${unit}`, labels[key] || key]}
      contentStyle={{ border: '1px solid #dce5f0', borderRadius: 10, boxShadow: '0 8px 32px #10234514' }} />
  </>
  return <div className="chart" style={{ height }} role="img"
    aria-label={holdout ? '평가일 관측값과 예측 비교' : dual ? '조치 없음과 선택 운영안의 잔류 차량 비교' : `${interval || 15}분 단위 ${labels[field]} 그래프`}>
    <ResponsiveContainer width="100%" height="100%">
      {dual || holdout ? <LineChart data={rows} margin={{ top: 14, right: 15, bottom: 5, left: 0 }}>
        {axes}
        <Line type="linear" dataKey={holdout ? 'actual' : 'baseline'} stroke={holdout ? '#213e64' : '#94a3b8'}
          strokeWidth={2} strokeDasharray={holdout ? undefined : '5 4'} dot={false} isAnimationActive={false} />
        <Line type="linear" dataKey={holdout ? 'recommended' : 'scenario'} stroke={holdout ? '#07846a' : '#0e63db'}
          strokeWidth={2.3} dot={false} isAnimationActive={false} />
        {holdout && showAi && <Line type="linear" dataKey="ai" stroke="#9766c1" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />}
      </LineChart> : <AreaChart data={rows} margin={{ top: 14, right: 15, bottom: 5, left: 0 }}>
        <defs><linearGradient id="areaFill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="#3285ee" stopOpacity={0.23} />
          <stop offset="100%" stopColor="#3285ee" stopOpacity={0.02} />
        </linearGradient></defs>
        {axes}
        {field === 'percent' && thresholds && <>
          <ReferenceLine y={thresholds.busy} stroke="#d08a2c" strokeDasharray="4 4" label={{ value: `혼잡 ${thresholds.busy}%`, fontSize: 10, fill: '#a25b13', position: 'insideTopLeft' }} />
          <ReferenceLine y={thresholds.full} stroke="#c2413b" strokeDasharray="4 4" label={{ value: '만차', fontSize: 10, fill: '#a3302b', position: 'insideTopLeft' }} />
        </>}
        <Area type="linear" dataKey={field} stroke="#1466de" strokeWidth={2.3} fill="url(#areaFill)" dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
      </AreaChart>}
    </ResponsiveContainer>
  </div>
}

function Bars({ rows, value = 'value', label = 'label', unit = '', max }) {
  const top = max ?? Math.max(...rows.map(row => Math.abs(row[value])), 1)
  return <div className="factor-wrap">{rows.map(row => <div className="factor" key={row[label]}>
    <span>{row[label]}</span><div className="factor-track"><div className={row[value] < 0 ? 'negative' : ''}
      style={{ width: `${Math.min(100, Math.abs(row[value]) / top * 100)}%` }} /></div>
    <strong>{row[value] < 0 ? '−' : row.signed ? '+' : ''}{number(Math.abs(Math.round(row[value] * 10) / 10))}{unit}</strong>
  </div>)}</div>
}

function GroupChart({ rows, height = 210 }) {
  return <div className="chart" style={{ height }} role="img" aria-label="조건별 평균 최대 점유율">
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={rows} margin={{ top: 12, right: 12, bottom: 4, left: 0 }}>
        <CartesianGrid vertical={false} stroke="#e8eef5" strokeDasharray="4 4" />
        <XAxis dataKey="label" tickLine={false} axisLine={false} tick={axisTick} interval={0} />
        <YAxis tickLine={false} axisLine={false} tick={axisTick} width={40} unit="%" />
        <Tooltip formatter={(value, key) => [key === 'peak_percent' ? `${value}%` : `${number(value)}대`, key === 'peak_percent' ? '평균 최대 점유율' : '평균 입차']} />
        <Bar dataKey="peak_percent" fill="#3c83db" radius={[4, 4, 0, 0]} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  </div>
}

function EventList({ events, empty = '조회 기간 내 확인된 공연 없음' }) {
  if (!events?.length) return <div className="context-list"><div><CalendarDays size={17} /><span><strong>{empty}</strong>
    <small>한국체육산업개발 공식 공연 캘린더 기준</small></span></div></div>
  return <div className="context-list">{events.map(event => <div key={event.name + event.start}><CalendarDays size={17} /><span>
    <strong>{event.url ? <a className="source-link" href={event.url} target="_blank" rel="noreferrer">{event.name}</a> : event.name}</strong>
    <small>{event.venue}{event.gate ? ` · 인근 ${event.gate}` : ''} · {dateAndTime(event.start)} 시작{event.time_parsed === false && event.url ? ' (시각 미상·기본값)' : ''}</small>
    <small>{event.audience == null ? event.audience_source : `관람객 ${number(event.audience)}명 · ${event.audience_source}`}</small>
  </span></div>)}</div>
}

function OccupancyTable({ rows, gates, thresholds, every = 1 }) {
  const shown = rows.filter((_, index) => index % every === 0)
  return <div className="table-scroll"><table className="heat"><thead><tr><th>시간</th>{gates.map(gate => <th key={gate}>{gate}</th>)}</tr></thead>
    <tbody>{shown.map(row => <tr key={row.time}><td>{time(row.time)}</td>{gates.map(gate => <td key={gate}>
      <Chip percent={row[gate]} thresholds={thresholds} /></td>)}</tr>)}</tbody></table></div>
}

function GateOutlook({ data, thresholds, setGate }) {
  const rows = data.by_gate.filter(row => row.capacity && row.capacity > 10).sort((a, b) => (b.peak_percent ?? 0) - (a.peak_percent ?? 0))
  return <div className="table-scroll"><table><thead><tr>
    <th>출입구</th><th>최대 점유율</th><th>최대 잔류</th><th>혼잡 구간 (시작~해소)</th><th>혼잡 가능 (상위 80%)</th><th>만차 예상</th><th>입차 · 집중</th><th>출차 · 집중</th>
  </tr></thead><tbody>
    {rows.map(row => <tr key={row.gate}>
      <td>{setGate ? <button className="table-link" onClick={() => setGate(row.gate)}><MapPin size={14} />{row.gate}</button> : row.gate}</td>
      <td><Chip percent={row.peak_percent} thresholds={thresholds} /></td>
      <td>{number(row.peak_remaining)}대 · {data.days > 1 ? dateAndTime(row.peak_time) : time(row.peak_time)}</td>
      <td>{windowText(row.busy_windows)}</td>
      <td>{row.risk_peak_percent == null ? '—' : <><Chip percent={row.risk_peak_percent} thresholds={thresholds} /> <small className="muted">{windowText(row.risk_busy_windows)}</small></>}</td>
      <td>{row.full_at ? <Chip percent={100} thresholds={thresholds}>{dateAndTime(row.full_at)}</Chip> : '—'}</td>
      <td>{number(row.entry_total)}대 · {time(row.peak_entry_time)}</td>
      <td>{number(row.exit_total)}대 · {time(row.peak_exit_time)}</td>
    </tr>)}
  </tbody></table></div>
}

function Comparison({ rows }) {
  return <div className="table-scroll"><table><thead><tr><th>운영안</th><th>최대 점유율</th><th>혼잡 지속</th><th>점유율 불균형</th>
    <th>초과 차량</th><th>미처리 출차</th><th>인력 부족</th><th>투입 인시</th><th>이동 차량</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.plan}><td>{row.plan}</td><td>{row.max_percent == null ? '—' : `${row.max_percent}%`}</td><td>{row.busy_minutes}분</td>
      <td>{row.imbalance}%p</td><td>{number(row.max_overflow)}대</td><td>{number(row.max_backlog)}대</td>
      <td>{number(row.staff_shortfall)}명·구간</td><td>{number(row.staff_hours)}시간</td><td>{number(row.moved)}대</td></tr>)}</tbody></table></div>
}

// ----- 운영 현황 -----
function remainingWindow(gate, after, key = 'busy_windows') {
  return (gate[key] ?? []).find(window => !after || !window.end || window.end > after)
}

function eventTiming(event, showDate = false) {
  if (event.time_parsed === false && event.url) return '공연 시각 확인 필요'
  const date = showDate ? `${workDate(event.start.slice(0, 10))} · ` : ''
  return event.end ? `${date}${clockRange(event.start, event.end)}${event.end_estimated ? ' (종료 예상)' : ''}` : `${date}${time(event.start)} 시작`
}

function EventSchedule({ events, after, showDate = false }) {
  const sorted = [...events].sort((a, b) => {
    const ended = event => Boolean(after && event.end && event.end <= after)
    return Number(ended(a)) - Number(ended(b)) || (ended(a) && ended(b) ? b.end.localeCompare(a.end) : a.start.localeCompare(b.start))
  })
  if (!sorted.length) return <p className="empty">등록된 공연이 없습니다.</p>
  return <ul className="event-schedule">{sorted.map(event => <li key={event.name + event.start}>
    <CalendarDays aria-hidden="true" size={18} />
    <div><strong>{event.url ? <a className="source-link" href={event.url} target="_blank" rel="noreferrer">{event.name}</a> : event.name}</strong>
      <span>{eventTiming(event, showDate)} · {event.venue}{event.gate ? ` · ${event.gate} 인근` : ''}</span></div>
  </li>)}</ul>
}

function GateBrief({ rows, after }) {
  const at = time
  return <ul className="gate-brief">{rows.map(row => {
    const expected = remainingWindow(row, after)
    const possible = !expected && remainingWindow(row, after, 'risk_busy_windows')
    const window = expected || possible
    const full = row.full_at && (!after || row.full_at >= after)
    const exit = row.peak_exit_time && (!after || row.peak_exit_time >= after)
    const level = full ? '만차 예상' : expected ? '혼잡 예상' : possible ? '혼잡 가능' : '혼잡 예보 없음'
    return <li key={row.gate}>
      <div className="gate-name"><MapPin size={17} aria-hidden="true" /><strong>{row.gate}</strong></div>
      <div className="gate-timing">
        <strong>{window ? `${at(window.start)}~${window.end ? at(window.end) : '이후'}` : full ? at(row.full_at) : exit ? `${at(row.peak_exit_time)} 출차 집중` : null}</strong>
        {window && full && <small>{at(row.full_at)}부터 만차 예상</small>}
        {possible && <small>상위 80% 예측 기준</small>}
      </div>
      <span className={`level ${full ? 'full' : expected ? 'busy' : possible ? 'watch' : 'ok'}`}>{level}</span>
    </li>
  })}</ul>
}

function shiftFocus(gates, events, after) {
  const next = gates.map(gate => ({ gate, window: remainingWindow(gate, after) }))
    .filter(item => item.window)
    .sort((a, b) => a.window.start.localeCompare(b.window.start) || b.gate.peak_percent - a.gate.peak_percent)[0]
  if (next) {
    const { gate, window } = next
    const active = after && window.start <= after
    return { title: `${gate.gate} 혼잡 ${active ? '대응' : '대비'}`, time: `${time(window.start)}~${window.end ? time(window.end) : '이후'} 혼잡 예상`,
      action: '안내 인력 배치와 인접 출입구 분산 가능 여부를 확인하세요.' }
  }
  const possible = gates.map(gate => ({ gate, window: remainingWindow(gate, after, 'risk_busy_windows') }))
    .filter(item => item.window)
    .sort((a, b) => a.window.start.localeCompare(b.window.start) || b.gate.risk_peak_percent - a.gate.risk_peak_percent)[0]
  if (possible) {
    const { gate, window } = possible
    return { title: `${gate.gate} 혼잡 가능성 대비`, time: `${time(window.start)}~${window.end ? time(window.end) : '이후'} 혼잡 가능 (상위 80% 예측)`,
      action: '공연일 피크는 일반 예측보다 높게 나타나는 경우가 많습니다. 현장 실측을 보며 안내 인력과 인접 출입구 유도를 준비하세요.' }
  }
  const event = events.filter(item => item.end && item.time_parsed !== false
      && (!after || (Date.parse(item.end) >= Date.parse(after) - 90 * 60_000 && Date.parse(item.end) <= Date.parse(after) + 3 * 3_600_000)))
    .sort((a, b) => (after ? Math.abs(Date.parse(a.end) - Date.parse(after)) - Math.abs(Date.parse(b.end) - Date.parse(after)) : a.end.localeCompare(b.end)))[0]
  if (event) {
    const simultaneous = events.filter(item => item.end === event.end && item.time_parsed !== false)
    const areas = [...new Set(simultaneous.map(item => item.gate || item.venue).filter(Boolean))]
    return { title: '공연 종료 후 출차 확인', time: `${time(event.end)} ${simultaneous.some(item => item.end_estimated) ? '종료 예상' : '종료'} · ${areas.join('·')} 인근`,
      action: '공연장 인근 출입구의 출차 흐름과 유도 인력 배치를 확인하세요.' }
  }
  return { title: '추가 혼잡 예보 없음', action: '오늘의 자동 배치안에서 안내 인력과 차량 동선을 확인할 수 있습니다.' }
}

function Overview({ status, day, navigate }) {
  const thresholds = status.thresholds
  const forecast = useRequest('/api/forecast?' + params({ day, interval: '60', revision: status.data_revision }))
  const isToday = day === status.today
  const live = useLive(isToday && !offline())
  const data = forecast.data
  const after = isToday ? seoulStamp() : null
  const gates = data?.by_gate.filter(row => status.main_gates.includes(row.gate)) ?? []
  const focus = data ? shiftFocus(gates, data.events, after) : null
  const aggregate = live?.aggregate_forecast
  const nextCount = aggregate?.rows[0]?.total
  const change = nextCount == null || !live?.available ? 0 : nextCount - live.total
  const currentLevel = !live?.available ? '수신 대기' : live.percent >= 100 ? '안내 기준 대수 초과'
    : live.percent >= thresholds.busy ? '주차 여유 적음' : '합계 기준 여유'
  const dayPeak = gates.reduce((highest, gate) => !highest || gate.peak_percent > highest.peak_percent ? gate : highest, null)
  return <>
    {forecast.error && <Notice danger>{forecast.error}</Notice>}
    {data && <>
      {data.retrospective && <Notice>선택일의 당시 예측을 재현한 화면입니다. 실측은 운영 보고서에서 볼 수 있습니다.</Notice>}
      <div className="workbench-grid">
        <section className="shift-focus" aria-labelledby="shift-focus-title">
          <div className="focus-label"><Clock3 size={18} aria-hidden="true" /> {isToday ? '지금 확인할 일' : '선택일 운영 포인트'}</div>
          <h2 id="shift-focus-title">{focus.title}</h2>
          {focus.time && <p className="focus-when">{focus.time}</p>}
          <p>{focus.action}</p>
          <button className="primary focus-action" onClick={() => navigate('operations')}>자동 배치안 보기 <ArrowRight size={17} /></button>
        </section>
        {isToday && !offline() ? <Card title="현재 주차 현황" extra="live-brief"
          action={<Radio size={20} className="live-icon" aria-hidden="true" />}>
          <div className="live-body">
            <div className="live-number">{live?.available ? <>{number(live.total)}<small>대</small></> : '—'}</div>
            <span className={`level ${live?.available ? live.percent >= 100 ? 'full' : live.percent >= thresholds.busy ? 'busy' : 'ok' : ''}`}>{currentLevel}</span>
            <p>동2문·남2문·북2문 합계{live?.available && ` · ${time(live.fetched_at)} 실측`}</p>
            {nextCount != null && live?.available && <div className="live-trend">
              {change < -50 ? <ArrowDownRight size={18} /> : change > 50 ? <ArrowUpRight size={18} /> : <Activity size={17} />}
              30분 뒤 {change < -50 ? '감소' : change > 50 ? '증가' : '비슷할'} 전망
            </div>}
          </div>
        </Card> : <Card title="가장 붐빌 것으로 예상되는 곳" extra="live-brief">
          <div className="live-body"><div className="live-number">{dayPeak?.gate ?? '—'}</div>
            {dayPeak && <><span className={`level ${tone(dayPeak.peak_percent, thresholds)}`}>{gateLevel(dayPeak.peak_percent, thresholds)}</span>
              <p>{time(dayPeak.peak_time)} 전후 · 출입구별 예측 기준</p></>}
          </div>
        </Card>}
      </div>
      <div className="workbench-grid">
        <Card title={isToday ? '출입구별 남은 시간 전망' : '출입구별 혼잡 전망'} extra="staff-card"
          action={<button className="text-button" onClick={() => navigate('forecast')}>혼잡 일정 <ChevronRight size={15} /></button>}>
          <GateBrief rows={gates} after={after} />
        </Card>
        <Card title={isToday ? '오늘 공연 일정' : '공연 일정'} extra="staff-card">
          <EventSchedule events={data.events} after={after} />
        </Card>
      </div>
      {isToday && !offline() && <Disclosure title="앞으로 2시간의 주차대수 상세" lazy><ShortTerm live={live} thresholds={thresholds} /></Disclosure>}
    </>}
    {forecast.loading && !data && <p className="empty" role="status">예측을 불러오는 중…</p>}
  </>
}

function ShortTerm({ live, thresholds }) {
  const nowcast = live?.nowcast
  const aggregate = live?.aggregate_forecast
  const observation = '공식'
  return <>
    <Card title="동2·남2·북2문 실시간 단기 예측"
      detail="공식 사이트와 같은 세 출입구 합계 · 기준 2,200대">
      {aggregate ? <>
        <div className="table-scroll"><table><thead><tr><th>예측 구간</th><th>대상 시각</th><th>예상 주차대수</th><th>예상 점유율</th></tr></thead>
          <tbody>{aggregate.rows.map(row => <tr key={row.at}><td>{row.horizon_minutes}분 후</td><td>{dateAndTime(row.at)}</td>
            <td>{number(row.total)}대</td><td><Chip percent={row.percent} thresholds={thresholds} /></td></tr>)}</tbody></table></div>
        <div className="card-footnote">{time(aggregate.anchor)} 예측 기준 · {observation} 합계 {number(aggregate.starting_total)}대 · {aggregate.rows[0].model}</div>
      </> : <Notice>최근 주차 합계를 기다리고 있습니다.</Notice>}
    </Card>
    <Card title="기존 실시간 보정과 출입구별 추정" detail="입출차 기록으로 만든 운영 예측">
    {nowcast ? <>
      <div className="chart" style={{ height: 220 }}>
        <ResponsiveContainer width="100%" height="100%"><LineChart data={nowcast.rows} margin={{ left: 12, right: 18 }}>
          <CartesianGrid vertical={false} stroke="#e8eef5" />
          <XAxis dataKey="time" tickFormatter={time} /><YAxis />
          <Tooltip labelFormatter={time} formatter={value => `${number(value)}대`} />
          <Line dataKey="baseline" name="기본 예측" stroke="#8799af" strokeDasharray="5 4" dot={false} />
          <Line dataKey="remaining" name="기존 실시간 보정" stroke="#008975" strokeWidth={2.5} dot={false} />
        </LineChart></ResponsiveContainer>
      </div>
      <div className="card-footnote">{time(nowcast.observed_at)} {observation} 합계 {number(nowcast.observed)}대 · 15분 전 {number(nowcast.recent['15'])} · 1시간 전 {number(nowcast.recent['60'])}</div>
    </> : <Notice>최근 10분 안에 수집된 실시간 합계가 필요합니다.</Notice>}
    {live?.gate_estimates?.length > 0 && <div className="table-scroll"><table><thead><tr><th>출입구</th><th>현재 잔류 추정</th><th>점유율 추정</th></tr></thead>
      <tbody>{live.gate_estimates.map(row => <tr key={row.gate}><td>{row.gate}</td><td>{number(row.remaining)}대</td>
        <td><Chip percent={row.percent} thresholds={thresholds} /></td></tr>)}</tbody></table></div>}
    </Card>
  </>
}

function useLive(enabled = true) {
  const [live, setLive] = useState(null)
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    const refresh = () => request('/api/live', controller.signal).then(setLive).catch(() => {
      if (!controller.signal.aborted) setLive({ available: false })
    })
    refresh()
    const timer = offline() ? null : setInterval(refresh, 60_000)
    return () => { controller.abort(); if (timer) clearInterval(timer) }
  }, [enabled])
  return live
}

// ----- AI 예측 -----
function ForecastFocus({ day, days, gates, events, thresholds, openPlan }) {
  const gate = [...gates].sort((a, b) => b.peak_percent - a.peak_percent)[0]
  if (!gate) return null
  const busy = peakWindow(gate, 'busy_windows')
  const full = peakWindow(gate, 'full_windows')
  const riskGate = !busy && [...gates].filter(item => item.risk_busy_windows?.length)
    .sort((a, b) => b.risk_peak_percent - a.risk_peak_percent)[0]
  const possible = riskGate?.risk_busy_windows[0]
  const event = events.find(item => item.gate === gate.gate && item.start.slice(0, 10) === gate.peak_time.slice(0, 10))
  const at = days > 1 ? dateAndTime : time
  return <section className={`forecast-focus ${full ? 'full' : busy ? 'busy' : possible ? 'watch' : 'ok'}`} aria-labelledby="forecast-focus-title">
    <div className="forecast-focus-top">
      <div><p>{workDate(day)}{days > 1 && `부터 ${days}일`}</p>
        <h2 id="forecast-focus-title">{busy ? `${gate.gate} ${full ? '만차' : '혼잡'} 예상` : possible ? `${riskGate.gate} 혼잡 가능` : '주요 출입구 혼잡 예보 없음'}</h2>
        {event && <div className="forecast-event"><CalendarDays size={16} aria-hidden="true" />
          <span>{event.venue} 공연 {time(event.start)} 시작{event.end && ` · ${time(event.end)} ${event.end_estimated ? '종료 예상' : '종료'}`}</span>
        </div>}
      </div>
      <button className="primary" onClick={() => openPlan(gate.peak_time.slice(0, 10))}>이날 배치안 보기 <ArrowRight size={17} /></button>
    </div>
    <dl className="forecast-milestones">
      {busy && <div><dt>혼잡 시작 예상</dt><dd>{at(busy.start)}</dd><small>기준 수용 대수의 {thresholds.busy}% 이상</small></div>}
      {possible && <div><dt>혼잡 가능 구간</dt><dd>{at(possible.start)}~{possible.end ? at(possible.end) : '이후'}</dd>
        <small>상위 80% 예측 {number(riskGate.risk_peak_percent)}% · 일반 예측 {number(riskGate.peak_percent)}%</small></div>}
      {full && <div><dt>만차 시작 예상</dt><dd>{at(full.start)}</dd><small>{full.end ? `${at(full.end)} 만차 해소 예상` : '조회 범위 내 해소 확인 어려움'}</small></div>}
      <div><dt>주차 차량이 가장 많은 시각</dt><dd>{at(gate.peak_time)}</dd>
        <small>{busy ? `예상 점유율 ${number(gate.peak_percent)}%` : `${gate.gate} · 예상 점유율 ${number(gate.peak_percent)}%`}</small></div>
      {busy && <div><dt>혼잡 해소 예상</dt><dd>{busy.end ? at(busy.end) : '계속 예상'}</dd><small>{busy.end ? `${thresholds.busy}% 기준 아래로 감소` : '조회 범위 내 해소 확인 어려움'}</small></div>}
    </dl>
    <p className="forecast-note">과거 입출차로 추정한 출입구별 이용 전망입니다. 만차 안내는 현장 상황을 확인한 뒤 결정하세요.{possible ? ` ${RISK_NOTE}입니다.` : ''}</p>
  </section>
}

function GateForecastList({ rows, days }) {
  const at = days > 1 ? dateAndTime : time
  return <div className="table-scroll"><table className="gate-forecast-list">
    <thead><tr><th>출입구</th><th>주차 혼잡 예상 구간</th><th>출차량이 가장 많은 시각</th></tr></thead>
    <tbody>{rows.map(gate => <tr key={gate.gate}>
      <th scope="row">{gate.gate}</th>
      <td>{gate.busy_windows.length ? gate.busy_windows.map(window => (
        <span className="gate-forecast-range" key={window.start}>{at(window.start)}~{window.end ? at(window.end) : '이후'}</span>
      )) : gate.risk_busy_windows?.length ? gate.risk_busy_windows.map(window => (
        <span className="gate-forecast-range possible" key={window.start}>{at(window.start)}~{window.end ? at(window.end) : '이후'} 혼잡 가능</span>
      )) : '혼잡 예보 없음'}</td>
      <td>{at(gate.peak_exit_time)}</td>
    </tr>)}</tbody>
  </table></div>
}

function ForecastPanel({ status, settings, change, navigate }) {
  const [field, setField] = useState('remaining')
  const state = useRequest('/api/forecast?' + params({ day: settings.date, days: settings.days, interval: settings.interval, gate: settings.gate, method: settings.method, revision: status.data_revision }))
  const outlook = useRequest('/api/outlook?' + params({ start: status.today, days: 14, revision: status.data_revision }))
  const data = state.data
  const target = field === 'percent' ? 'remaining' : field
  const chooseDay = (date, days = 1) => change({ date, days })
  const upcoming = new Date(status.today + 'T00:00:00Z').getUTCDay()
  const thresholds = status.thresholds
  const gates = data?.by_gate.filter(row => status.main_gates.includes(row.gate)) ?? []
  return <>
    <Card title="다가오는 7일" extra="staff-card">
      {outlook.error && <Notice danger>{outlook.error}</Notice>}
      {outlook.loading && !outlook.data && <p className="empty" role="status">일정을 불러오는 중…</p>}
      {outlook.data && <div className="calendar-preview">{outlook.data.days.slice(0, 7).map(row => {
        const risk = row.level !== '보통'
        return <button className="day-tile" key={row.date} aria-pressed={row.date === settings.date && settings.days === 1} onClick={() => chooseDay(row.date)}>
          <strong>{row.date === status.today ? '오늘' : `${row.date.slice(5).replace('-', '/')} (${weekdayName(row.date)})`}</strong>
          <span className={`level ${levelClass(row.level)}`}>{levelLabel(row)}</span>
          <small>{risk ? `가장 붐빌 때 ${time(row.worst.peak_time)}` : row.events.length ? `공연 ${row.events.length}회` : '공연 없음'}</small>
        </button>
      })}</div>}
    </Card>
    <Disclosure title="다른 날짜나 기간 조회" extra="small-disclosure">
    <div className="filters staff-filters">
      <Input label="기준 날짜"><DateField value={settings.date} set={value => chooseDay(value, settings.days)} /></Input>
      <Input label="조회 기간"><select value={settings.days} onChange={e => change({ days: Number(e.target.value) })}>
        <option value="1">하루</option><option value="2">이틀</option><option value="7">일주일</option></select></Input>
      <div className="quick" role="group" aria-label="날짜 바로가기">
        <button onClick={() => chooseDay(addDay(status.today, upcoming === 0 ? -1 : 6 - upcoming), 2)}>이번 주말</button>
        <button onClick={() => chooseDay(addDay(status.today, (8 - upcoming) % 7 || 7), 7)}>다음 주</button>
      </div>
    </div>
    </Disclosure>
    {state.error && <Notice danger>{state.error}</Notice>}
    {state.loading && !data && <p className="fetching" role="status">예측을 불러오는 중…</p>}
    {data && <div className={state.loading ? 'updating stack' : 'stack'} aria-busy={state.loading}>
      <ForecastFocus day={data.date} days={data.days} gates={gates} events={data.events} thresholds={thresholds}
        openPlan={date => { chooseDay(date); navigate('operations') }} />
      <div className="workbench-grid">
        <Card title="출입구별 주차와 출차" detail="주차 혼잡은 주차된 차량 수, 출차 집중은 나가는 차량 수를 기준으로 봅니다." extra="staff-card">
          <GateForecastList rows={gates} days={data.days} />
        </Card>
        <Card title="선택한 기간의 공연" extra="staff-card">
          {data.days === 1 ? <EventSchedule events={data.events} /> : <EventList events={data.events} />}
        </Card>
      </div>
      <Disclosure title="출입구별 상세 그래프와 예측 설정" lazy>
      <div className="filters staff-filters">
        <Input label="시간 단위"><select value={settings.interval} onChange={e => change({ interval: e.target.value })}>
          <option value="15">15분</option><option value="30">30분</option><option value="60">1시간</option></select></Input>
        <Input label="출입구"><GateSelect gates={status.gates} value={settings.gate} set={gate => change({ gate })} /></Input>
        <Input label="예측 방식"><select value={settings.method} onChange={e => change({ method: e.target.value })}>
          {Object.entries(METHODS).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Input>
      </div>
      <Notice>{data.retrospective ? `${data.date} 자정에 발행했다고 가정한 재현 예측입니다. ` : `${dateAndTime(data.issued_at)} 발행 예측입니다. `}
        기준 패턴: 전일 {data.reference.previous || '—'} · 같은 요일 {data.reference.week || '—'}
        {data.reference.analog ? ' (1년 전 같은 요일 실적)' : data.reference.stale ? ' (가장 최근 같은 요일 실적)' : ''} · 공연 {data.events.length}회차 · 기상 예보 {data.weather?.length ?? 0}시간
        {data.reference.stale ? ' · 학습 데이터 범위 밖 날짜라 AI 모델로 예측합니다.' : ''}</Notice>
      <Card title="시간대별 주차 수요" detail="입출차는 구간 합계, 잔류 차량·점유율은 구간 마지막 값"
        action={<Switch options={LABEL} value={field} set={setField} label="표시 지표" />}>
        <Trend rows={data.rows} field={field} interval={data.interval} range={data.days} thresholds={thresholds} />
        <div className="chart-footer"><span className="legend"><i />{LABEL[field]}</span>
          <span>{data.interval}분 간격 · {data.method === 'recommended' ? data.reference.methods[target] : data.method === 'ai' ? (data.reference.ai_methods ?? status.selected)[target] : METHODS[data.method]}</span></div>
      </Card>
      <Card title="출입구별 예상 수요와 혼잡 시각" detail="잔류 차량은 입차한 출입구를 기준으로 추정합니다.">
        <GateOutlook data={data} thresholds={thresholds} setGate={gate => change({ gate })} />
      </Card>
      {!!data.weather?.length && <Card title="예측에 반영한 날씨" detail="발행 시점에 사용 가능한 기온·강수량·습도·풍속">
        <div className="table-scroll"><table><thead><tr><th>시각</th><th>기온</th><th>강수</th><th>습도</th><th>풍속</th></tr></thead><tbody>
          {data.weather.filter(row => Number(row.time.slice(11, 13)) % 6 === 0).map(row => <tr key={row.time}><td>{dateAndTime(row.time)}</td>
            <td>{number(row.weather_temperature)}°C</td><td>{number(row.weather_rain_mm)}mm</td><td>{number(row.weather_humidity)}%</td><td>{number(row.weather_wind)}m/s</td></tr>)}
        </tbody></table></div>
      </Card>}
      {data.occupancy.length > 0 && <Card title="시간대별 주차장 점유율" detail={data.days > 1 ? '첫날 08~23시 · 1시간 최대값' : '08~23시 · 1시간 최대값'}>
          <OccupancyTable rows={data.occupancy.filter(row => row.time.slice(0, 10) === data.date && Number(row.time.slice(11, 13)) >= 8)} gates={status.main_gates} thresholds={thresholds} />
      </Card>}
      </Disclosure>
    </div>}
    <Disclosure title="14일 전체 비교표" lazy><Card title="날짜별 혼잡도 비교" detail={`출입구별 예상 최대 점유율 · ${RISK_NOTE}`}>
      {outlook.error && <Notice danger>{outlook.error}</Notice>}
      {outlook.data && <div className="table-scroll"><table><thead><tr><th>날짜</th><th>등급</th>{status.main_gates.map(gate => <th key={gate}>{gate}</th>)}<th>예상 입차</th><th>공연</th></tr></thead>
        <tbody>{outlook.data.days.map(row => <tr key={row.date}>
          <td><button className="table-link" onClick={() => chooseDay(row.date)}>{row.date.slice(5)} ({weekdayName(row.date)}){row.holiday ? ' · 휴일' : ''}</button></td>
          <td><span className={`chip ${levelClass(row.level)}`}>{row.level}</span></td>
          {row.gates.map(item => <td key={item.gate}><Chip percent={item.peak_percent} thresholds={thresholds} /> <small className="muted">{time(item.peak_time)}</small></td>)}
          <td>{number(row.entries)}대</td><td className="wrap">{row.events.length ? [...new Set(row.events.map(event => event.venue))].join(', ') : '—'}</td>
        </tr>)}</tbody></table></div>}
    </Card></Disclosure>
  </>
}

// ----- 혼잡 요인 분석 -----
function Factors({ status, day }) {
  const [gate, setGate] = useState(status.main_gates[0] || status.gates[0])
  const [slot, setSlot] = useState(72)
  const [target, setTarget] = useState('remaining')
  const [globalTarget, setGlobalTarget] = useState('remaining')
  const prediction = useRequest('/api/explain?' + params({ day, gate, slot, target }))
  const global = useRequest('/api/importance?' + params({ target: globalTarget }))
  const groups = useRequest('/api/factors')
  const data = prediction.data
  const percent = target === 'remaining' && data?.capacity
  return <>
    <div className="split">
      <Card title="예측값에 기여한 변수" detail={`${day} · TreeSHAP 기여도 (${percent ? '점유율 %p' : '차량 대수'})`}
        action={<div className="inline-controls compact">
          <GateSelect gates={status.gates} value={gate} set={setGate} all={false} /><TimeSelect value={slot} set={setSlot} />
          <TargetSelect value={target} set={setTarget} />
        </div>}>
        {prediction.error && <Notice danger>{prediction.error}</Notice>}
        {data ? <div aria-busy={prediction.loading}>
          <div className="factor-stats pad"><span>모델 <strong>{data.model}</strong></span>
            {data.anchor_label && <span>{data.anchor_label} <strong>{percent ? `${Math.round(data.anchor / data.capacity * 100)}%` : `${number(Math.round(data.anchor))}대`}</strong></span>}
            <span>기준 예측 <strong>{percent ? `${Math.round(data.base / data.capacity * 100)}%` : `${number(Math.round(data.base))}대`}</strong></span>
            <span>최종 예측 <strong>{percent ? `${Math.round(data.prediction / data.capacity * 100)}%` : `${number(data.prediction)}대`}</strong></span>
            <span>관람객 <strong>{data.inputs.event_count && !data.inputs.event_audience ? '자료 없음' : `${number(data.inputs.event_audience)}명`}</strong></span><span>동시 공연 <strong>{data.inputs.event_count}개</strong></span></div>
          <Bars rows={data.factors.filter(item => Math.abs(item.value) >= 0.05).map(item => ({ label: item.label, value: percent ? item.percent : item.value, signed: true }))} unit={percent ? '%p' : '대'} />
          <div className="card-footnote">{data.anchor_label ? `모델은 ${data.anchor_label} 실측에서 출발해 변화량을 예측합니다. 기준 예측은 그 값에 평균 변화량을 더한 값이고, 막대는 이번 예측에서 각 변수가 더하거나 뺀 양입니다. ` : ''}SHAP은 예측에 기여한 정도이며 실제 인과관계를 확정하지 않습니다.</div>
        </div> : <p className="empty">예측 근거를 불러오는 중…</p>}
      </Card>
      <Card title="전체 변수 영향력" detail="평가 기간 입력 2만 건의 평균 |SHAP| (차량 대수)"
        action={<Switch options={TARGET_SHORT} value={globalTarget} set={setGlobalTarget} label="대상" />}>
        {global.data ? <Bars rows={global.data.factors.slice(0, 10)} unit="대" /> : <p className="empty">계산 중…</p>}
      </Card>
    </div>
    {groups.error && <Notice danger>{groups.error}</Notice>}
    {groups.data && <>
      <div className="split even">
        <Card title="공연 개최일과 일반 날짜" detail={`${status.history.year}년 일별 평균 · 출입구 최대 점유율 기준`}><GroupChart rows={groups.data.event} /><GroupTable rows={groups.data.event} /></Card>
        <Card title="주말·평일·공휴일 비교" detail={`${status.history.year}년 일별 평균`}><GroupChart rows={groups.data.day_type} /><GroupTable rows={groups.data.day_type} /></Card>
      </div>
      <div className="split even">
        <Card title="동시 개최 공연 수에 따른 혼잡도" detail="하루 중 가장 많이 겹친 공연 수 기준"><GroupChart rows={groups.data.shows} /><GroupTable rows={groups.data.shows} /></Card>
        <Card title="공연 관람객 규모에 따른 혼잡도" detail="연계 데이터의 시간별 관람객 수 최대값"><GroupChart rows={groups.data.audience} /><GroupTable rows={groups.data.audience} /></Card>
      </div>
      <div className="split even">
        <Card title="월별 혼잡도" detail="계절에 따른 변화"><GroupChart rows={groups.data.month} /></Card>
        {groups.data.weather?.rain && <Card title="강수 여부에 따른 혼잡도" detail="서울 기상 관측과 입출차 관측이 겹치는 날짜"><GroupTable rows={groups.data.weather.rain} /></Card>}
      </div>
      {groups.data.weather?.temperature && <Card title="기온대별 혼잡도" detail="서울 일평균 기온 기준"><GroupChart rows={groups.data.weather.temperature} /><GroupTable rows={groups.data.weather.temperature} /></Card>}
    </>}
  </>
}

function GroupTable({ rows }) {
  return <div className="table-scroll"><table><thead><tr><th>구분</th><th>일수</th><th>평균 입차</th><th>평균 최대 잔류</th><th>평균 최대 점유율</th><th>혼잡일</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.label}><td>{row.label}</td><td>{row.days}일</td><td>{number(row.entries)}대</td>
      <td>{number(row.peak_remaining)}대</td><td>{row.peak_percent}%</td><td>{row.busy_days}일</td></tr>)}</tbody></table></div>
}

// ----- 모델 평가 -----
function Evaluation({ status }) {
  const evalState = useRequest('/api/evaluation')
  const [target, setTarget] = useState('remaining')
  const [horizon, setHorizon] = useState('1')
  const scores = evalState.data
  if (evalState.error) return <Notice danger>{evalState.error}</Notice>
  if (!scores) return <p className="empty">평가 결과를 불러오는 중…</p>
  const table = scores.horizons[horizon][target]
  const total = scores.total_hourly[target]
  return <>
    <Card title="시계열 검증 · 15분 × 출입구" detail={`학습 ${scores.train_range[0]} ~ ${scores.train_range[1]} (${scores.training_days}일) · 평가 ${scores.days[0]} ~ ${scores.days.at(-1)} (${scores.days.length}일) · 최종 재학습 ${scores.refit_days}일`}
      action={<div className="inline-controls compact"><Switch options={{ 1: '1일 전 예측', 7: '7일 전 예측' }} value={horizon} set={setHorizon} label="예측 시점" />
        <Switch options={TARGET_SHORT} value={target} set={setTarget} label="대상" /></div>}>
      <div className="table-scroll"><table><thead><tr><th>비교 모델</th><th>MAE</th><th>RMSE</th><th>R²</th></tr></thead>
        <tbody>{scores.models.map(model => {
          const score = table[model.key]
          return <tr key={model.key}><td>{model.name}{scores.selected[target] === model.key && <span className="table-tag">AI 예측</span>}
            {scores.recommended_by_horizon[horizon][target] === model.key && <span className="table-tag best">선택 예측</span>}</td>
            <td>{number(score.mae)}</td><td>{number(score.rmse)}</td><td>{number(score.r2)}</td></tr>
        })}</tbody></table></div>
      <div className="card-footnote">예측 시점 이후의 실측은 입력에 넣지 않습니다. 1일 전 예측은 전날까지, 7일 전 예측은 일주일 전까지의 기록만 사용합니다. 서비스 예측은 발행 간격이 하루면 1일 전, 그보다 길면 7일 전 평가에서 MAE가 가장 낮은 방식을 씁니다.</div>
    </Card>
    <div className="split even">
      <Card title="전체 합계 · 시간별 비교" detail="모든 출입구를 합친 시간별 값 · 평가 기간 전체 (1일 전)">
        <MethodTable rows={total} />
        {scores.sarimax.status === 'evaluated' && scores.sarimax.metrics[target] && <>
          <div className="card-footnote">SARIMAX는 이어진 시계열이 필요해 {scores.sarimax.train[0]}~{scores.sarimax.train[1]}로 학습하고 {scores.sarimax.test[0]}~{scores.sarimax.test[1]}를 하루씩 롤링 예측했습니다.{scores.sarimax.gap_days ? ` 원본에 없는 말일 ${scores.sarimax.gap_days}일은 결측으로 두었습니다.` : ''} 아래는 같은 날짜의 비교입니다.</div>
          <MethodTable rows={{ ...scores.sarimax.same_days[target], sarimax: scores.sarimax.metrics[target] }} />
          <div className="card-footnote">{scores.sarimax.order}</div>
        </>}
      </Card>
      <Card title="점유율 산출 방식 비교" detail="잔류 차량을 직접 예측 vs 입차·출차 예측을 누적 (전체 합계, 15분)">
        {scores.cumulative && <div className="table-scroll"><table><thead><tr><th>방식</th><th>MAE</th><th>RMSE</th><th>R²</th></tr></thead><tbody>
          <tr><td>직접 예측 · {scores.cumulative.direct_model}</td><td>{number(scores.cumulative.direct.mae)}</td><td>{number(scores.cumulative.direct.rmse)}</td><td>{number(scores.cumulative.direct.r2)}</td></tr>
          <tr><td>입출차 누적 · {scores.cumulative.flow_models}</td><td>{number(scores.cumulative.cumulative.mae)}</td><td>{number(scores.cumulative.cumulative.rmse)}</td><td>{number(scores.cumulative.cumulative.r2)}</td></tr>
        </tbody></table></div>}
        <div className="card-footnote">누적 방식은 전날 23:45 실측 재차량에서 출발해 예측 입차 − 예측 출차를 더합니다.</div>
      </Card>
    </div>
    <Card title="혼잡 시간대 판정 정확도" detail={`평가 기간 15분 구간 · 점유율 ${scores.thresholds.busy}% 이상을 혼잡으로 판정 (1일 전 예측)`}>
      <div className="table-scroll"><table><thead><tr><th>출입구</th><th>혼잡 기준</th><th>실제 혼잡 구간</th><th>예측 혼잡 구간</th><th>정밀도</th><th>재현율</th><th>F1</th><th>정확도</th><th>일 최대 시각 오차(중앙값)</th></tr></thead>
        <tbody>{Object.entries(scores.congestion).map(([gate, row]) => <tr key={gate}><td>{gate}</td><td>{number(row.threshold)}대</td>
          <td>{number(row.actual_slots)}</td><td>{number(row.predicted_slots)}</td><td>{row.precision ?? '—'}</td><td>{row.recall ?? '—'}</td>
          <td>{row.f1 ?? '—'}</td><td>{(row.accuracy * 100).toFixed(1)}%</td><td>{row.peak_time_error_median_minutes}분</td></tr>)}</tbody></table></div>
    </Card>
    {scores.busy_detection && <Card title="혼잡 판정: 일반 예측 vs 상위 80% 예측"
      detail={`일반 예측은 공연일·가을 주말 피크를 낮게 잡습니다. 화면의 '혼잡 가능'은 상위 80% 예측이 수용 대수의 ${scores.thresholds.risk_busy ?? 85}%를 넘을 때입니다. 출입구·날짜 단위는 하루 중 한 번이라도 혼잡(${scores.thresholds.busy}%)했는지 봅니다 (1일 전 예측).`}>
      <div className="table-scroll"><table><thead><tr><th>출입구</th><th>판정 기준</th><th>실제 혼잡일</th><th>미리 잡은 날</th><th>날짜 재현율</th><th>날짜 정밀도</th><th>구간 재현율</th><th>구간 정밀도</th></tr></thead>
        <tbody>{Object.entries(scores.busy_detection).flatMap(([gate, kinds]) => Object.entries(kinds).map(([kind, row]) => <tr key={gate + kind}>
          <td>{gate}</td><td>{kind === 'upper' ? `상위 80% ≥ ${scores.thresholds.risk_busy ?? 85}% (혼잡 가능)` : `일반 예측 ≥ ${scores.thresholds.busy}% (혼잡 예상)`}</td>
          <td>{number(row.days.actual_slots)}일</td><td>{number(Math.round((row.days.recall ?? 0) * row.days.actual_slots))}일</td>
          <td>{row.days.recall ?? '—'}</td><td>{row.days.precision ?? '—'}</td><td>{row.slots.recall ?? '—'}</td><td>{row.slots.precision ?? '—'}</td></tr>))}</tbody></table></div>
      <div className="card-footnote">2025년 4~12월 월별 롤링 검증(각 달을 그 이전 날짜로 학습)에서 주요 3개 출입구의 혼잡일 80일 중 일반 예측은 28.8%(정밀도 66%), 혼잡 가능 판정은 63.8%(정밀도 57%)를 미리 잡았습니다. 남2문 9~12월 혼잡일은 8일 중 1일에서 4일로 늘었습니다.</div>
    </Card>}
    <Card title="만차 시간대 판정" detail="추정 기준 수용 대수 100%를 넘은 15분 구간 · 1일 전 예측">
      <div className="table-scroll"><table><thead><tr><th>출입구</th><th>관측 구간</th><th>예측 구간</th><th>정밀도</th><th>재현율</th><th>정확도</th></tr></thead>
        <tbody>{Object.entries(scores.congestion).filter(([, row]) => row.full).map(([gate, row]) => <tr key={gate}><td>{gate}</td><td>{number(row.full.actual_slots)}</td>
          <td>{number(row.full.predicted_slots)}</td><td>{row.full.precision ?? '—'}</td><td>{row.full.recall ?? '—'}</td><td>{(row.full.accuracy * 100).toFixed(1)}%</td></tr>)}</tbody></table></div>
    </Card>
    <Backtest dates={scores.days} status={status} />
  </>
}

function MethodTable({ rows }) {
  const names = { previous_day: '전일 기준', previous_week: '전주 기준', xgb: 'XGBoost', lgb: 'LightGBM', sarimax: 'SARIMAX' }
  const best = Object.entries(rows).sort((a, b) => a[1].mae - b[1].mae)[0]?.[0]
  return <div className="table-scroll"><table><thead><tr><th>방식</th><th>MAE</th><th>RMSE</th><th>R²</th></tr></thead>
    <tbody>{Object.entries(rows).map(([key, score]) => <tr key={key}><td>{names[key]}{key === best && <span className="table-tag best">최저 오차</span>}</td>
      <td>{number(score.mae)}</td><td>{number(score.rmse)}</td><td>{number(score.r2)}</td></tr>)}</tbody></table></div>
}

function Backtest({ dates: allDates, status }) {
  const dates = offline() && STATIC_BACKTEST.length ? allDates.filter(value => STATIC_BACKTEST.includes(value)) : allDates
  const [day, setDay] = useState(dates.at(-1))
  const [gate, setGate] = useState('all')
  const [target, setTarget] = useState('remaining')
  const [horizon, setHorizon] = useState('1')
  const trace = useRequest('/api/backtest?' + params({ day, gate, target, horizon }))
  return <Card title="평가일 관측값과 예측 비교" detail="학습에 넣지 않았던 날짜에서 당시 조건으로 만든 예측선을 다시 표시합니다.">
    <div className="inline-controls">
      <Input label="평가일"><select value={day} onChange={e => setDay(e.target.value)}>{dates.map(value => <option key={value} value={value}>{value} ({weekdayName(value)})</option>)}</select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
      <Input label="지표"><TargetSelect value={target} set={setTarget} /></Input>
      <Input label="예측 시점"><select value={horizon} onChange={e => setHorizon(e.target.value)}><option value="1">1일 전</option><option value="7">7일 전</option></select></Input>
    </div>
    {trace.error && <Notice danger>{trace.error}</Notice>}
    {trace.data && <>
      <Trend rows={trace.data.rows} holdout showAi={trace.data.recommended !== trace.data.ai} height={246} />
      <div className="chart-footer comparison-legend"><span className="legend actual"><i />관측값</span>
        <span className="legend chosen"><i />선택 예측 · {trace.data.recommended}</span>
        {trace.data.recommended !== trace.data.ai && <span className="legend machine"><i />AI 예측 · {trace.data.ai}</span>}</div>
    </>}
  </Card>
}

// ----- 운영 의사결정 -----
function staffingPeriods(rows, gates, stop) {
  const byTime = new Map()
  for (const row of rows) {
    if (!byTime.has(row.time)) byTime.set(row.time, {})
    byTime.get(row.time)[row.gate] = row.staff
  }
  const times = [...byTime.keys()]
  const periods = []
  for (const [index, start] of times.entries()) {
    const people = gates.map(gate => byTime.get(start)[gate] ?? 0)
    const end = times[index + 1] ?? stop
    const last = periods.at(-1)
    if (last && last.people.every((count, position) => count === people[position])) last.end = end
    else periods.push({ start, end, people })
  }
  return periods
}

function DispatchTable({ data, gates, focusGate = data.basis?.gate }) {
  const periods = staffingPeriods(data.rows, gates, data.end)
  return <div className="table-scroll"><table className="dispatch-table">
    <thead><tr><th scope="col">근무 시간</th>{gates.map(gate => <th key={gate} scope="col" className={gate === focusGate ? 'focus-gate' : ''}>{gate}</th>)}</tr></thead>
    <tbody>{periods.map(period => <tr key={period.start}>
      <th scope="row">{clockRange(period.start, period.end)}</th>
      {period.people.map((count, index) => <td key={gates[index]} className={gates[index] === focusGate ? 'focus-gate' : ''}>{count}명</td>)}
    </tr>)}</tbody>
  </table></div>
}

function DiversionList({ moves }) {
  if (!moves.length) return <p className="empty">별도 차량 분산을 권장하는 구간이 없습니다.</p>
  return <ul className="diversion-list">{moves.map(move => <li key={move.from + move.to}>
    <strong>{move.from} 진입 차량을 {move.to}으로</strong>
    <span>이 운영 시간에 약 {number(move.vehicles)}대 유도</span>
    {move.windows?.length > 0 && <ul>{move.windows.map(window => <li key={window.start}>
      <time>{clockRange(window.start, window.end)}</time><span>{number(window.vehicles)}대</span>
    </li>)}</ul>}
  </li>)}</ul>
}

function Operations({ status, day, applied }) {
  const names = status.main_gates
  const automatic = useRequest(names.length ? '/api/recommendation?' + params({ day, revision: status.data_revision }) : null)
  const [customSlot, setSlot] = useState(null)
  const [customLength, setLength] = useState(null)
  const [gatePlans, setGatePlans] = useState(() => names.map(name => ({
    name, capacity: status.capacity[name], minimum_staff: 1, closed_spaces: 0, extra_exit_lanes: 0, starting_vehicles: null, ...status.operations_defaults[name],
  })))
  const [form, setForm] = useState({ staff: null, target_percent: 85, reroute: true, method: 'optimized', divert_share: 40, shift_hours: 4, vehicles_per_staff: 40, exit_limit_per_staff: '', surge_out: 0, surge_gate: names[0], venue_gate: '' })
  const [chartGate, setChartGate] = useState(names[0])
  const [custom, setCustom] = useState({})
  const [paused, setPaused] = useState(false)
  const [draft, setDraft] = useState(null)
  const [staffUpdate, setStaffUpdate] = useState({})
  const base = automatic.data
  const slot = customSlot ?? slotAt(base?.start) ?? 64
  const automaticLength = base ? (Date.parse(base.end) - Date.parse(base.start)) / 900_000 : 16
  const length = customLength ?? automaticLength
  const durations = [...new Set([8, 16, 24, 32, 48, automaticLength])].sort((a, b) => a - b)
  const data = custom.data ?? base
  const dailyStaff = base?.staff ?? 12
  const saveStaff = async event => {
    event.preventDefault()
    setStaffUpdate({ loading: true })
    try {
      const saved = await request('/api/staff-data/staffing/' + day, undefined, { staff: Number(draft ?? dailyStaff) }, 'PUT')
      setStaffUpdate({ staff: saved.staff, revision: saved.revision })
      setDraft(null)
      setCustom({})
      setForm(old => ({ ...old, staff: null }))
      applied(saved.revision)
    } catch (error) { setStaffUpdate({ error: error.message }) }
  }
  const set = (key, value) => setForm(old => ({ ...old, [key]: value }))
  const change = (index, key, value) => setGatePlans(items => items.map((item, i) => i === index ? { ...item, [key]: value } : item))
  const runScenario = async event => {
    event?.preventDefault()
    setPaused(true)
    try {
      const staff = form.staff ?? dailyStaff
      const data = await request('/api/simulate?' + params({ day, slot, slots: length }), undefined, {
        ...form, staff, gates: gatePlans, venue_gate: form.venue_gate || null, exit_limit_per_staff: form.exit_limit_per_staff === '' ? null : Number(form.exit_limit_per_staff),
      })
      setCustom({ data: { ...data, staff }, error: null })
    } catch (error) { setCustom(previous => ({ ...previous, error: error.message })) } finally { setPaused(false) }
  }
  const baseline = data?.comparison[0]
  const selected = data?.comparison.at(-1)
  const shortfall = data?.rows.reduce((highest, row) => row.need > row.staff && (!highest || row.need - row.staff > highest.need - highest.staff) ? row : highest, null)
  const basis = data?.basis
  const applying = typeof staffUpdate.revision === 'number' && (staffUpdate.revision > status.data_revision || automatic.loading)
  return <>
    {!names.length && <Notice>주요 출입구 기록을 불러올 수 없습니다.</Notice>}
    {automatic.loading && !base && names.length > 0 && <p className="empty" role="status">선택한 날짜의 운영안을 계산하는 중…</p>}
    {automatic.error && <Notice danger>{automatic.error}</Notice>}
    {data && <>
      <section className="dispatch-header" aria-labelledby="dispatch-title">
        <div><p>{workDate(day)} · {custom.data ? '조건을 조정한 운영안' : '자동 추천 운영안'}</p>
          <h2 id="dispatch-title">{basis?.kind === 'congestion' ? `${basis.gate} 혼잡 대응 배치`
            : basis?.kind === 'event' ? '공연 전후 안내 배치' : '차량이 많이 오가는 시간대 배치'}</h2>
          <div className="dispatch-when"><Clock3 size={18} aria-hidden="true" /> <strong>{clockRange(data.start, data.end)}</strong> · 가용 인력 {data.staff}명 기준</div>
          <p>공연일 피크에 대비해 수요를 넉넉히 잡은 계획용 예측(실제 수요가 이 값 이하일 확률 80%)으로 계산했습니다.</p>
          {basis?.event && <p>{basis.event.venue} · {eventTiming(basis.event)}</p>}
          {basis?.kind === 'congestion' && <p>{basis.gate} 주차 차량이 가장 많은 시각 {time(basis.peak_at)}</p>}
          <button className="text-button" type="button" onClick={() => document.getElementById('exit-guidance')?.scrollIntoView({ block: 'start' })}>
            출차 유도안 보기 <ChevronDown size={16} aria-hidden="true" />
          </button>
        </div>
        {base && <form className="daily-staff" onSubmit={saveStaff}>
          <div className="daily-staff-fields"><Input label="이날 가용 인력 (명)"><input type="number" min="3" max="100"
            value={draft ?? (applying ? staffUpdate.staff : dailyStaff)} required onChange={event => setDraft(event.target.value)} /></Input>
            <button className="primary" type="submit" disabled={staffUpdate.loading || applying}>{staffUpdate.loading || applying ? '계산 중…' : '저장하고 다시 계산'}</button></div>
          {staffUpdate.error ? <Notice danger>{staffUpdate.error}</Notice> : applying ? <small role="status">새 인원으로 배치안을 계산하고 있습니다.</small>
            : <small>{base.staff_source === 'saved' ? `이 날짜에 ${dailyStaff}명 저장됨` : '날짜별로 저장됩니다. 기본값은 12명입니다.'}</small>}
          {custom.data && <button className="text-button" type="button" onClick={() => setCustom({})}>자동 추천으로 돌아가기</button>}
        </form>}
      </section>
      {shortfall && <div className="dispatch-alert"><AlertTriangle size={19} aria-hidden="true" /><div>
        <strong>{dateAndTime(shortfall.time)} {shortfall.gate}에 인력 {shortfall.need - shortfall.staff}명 보강 검토</strong>
        <p>예상 차량 처리량 기준으로 계산한 가장 큰 인력 부족입니다.</p>
      </div></div>}
      <div className="workbench-grid dispatch-grid">
        <Card title="출입구별 배치 인원" detail="같은 시간대에 각 출입구에 배치할 인원입니다." extra="staff-card">
          <DispatchTable data={data} gates={names} />
        </Card>
        <Card title="신규 차량 유도" detail="현장에서 진입을 안내할 출입구와 시간입니다." extra="staff-card">
          <DiversionList moves={data.moves} />
        </Card>
      </div>
      {baseline && selected && <Card title="배치안 적용 시 예상 변화" detail="같은 예측 수요에 조치를 하지 않았을 때와 비교했습니다." extra="staff-card">
        <div className="effect-grid">
          <div><span>혼잡 시간</span><strong>{baseline.busy_minutes}분 → {selected.busy_minutes}분</strong></div>
          <div><span>수용 기준 초과 차량 (최대)</span><strong>{number(baseline.max_overflow)}대 → {number(selected.max_overflow)}대</strong></div>
          <div><span>출차 대기 차량 (최대)</span><strong>{number(baseline.max_backlog)}대 → {number(selected.max_backlog)}대</strong></div>
        </div>
      </Card>}
    </>}
    {names.length > 0 && <ExitGuidancePanel status={status} day={day} />}
    <Departure status={status} day={day} />
    {custom.error && <Notice danger>{custom.error}</Notice>}
    {names.length > 0 && <Disclosure title="현장 조건이 다를 때 배치안 조정" lazy>
    <Card title="근무 조건" detail="실제 인원이나 폐쇄 구역이 다를 때 바꿔 계산하세요." extra="staff-card">
      <form className="scenario-form" onSubmit={runScenario}>
        <div className="form-grid shift-inputs">
          <Input label="시작 시간"><TimeSelect value={slot} set={setSlot} /></Input>
          <Input label="운영 기간"><select value={length} onChange={e => setLength(Number(e.target.value))}>
            {durations.map(duration => <option key={duration} value={duration}>{duration / 4}시간</option>)}</select></Input>
          <Input label="이 배치안의 가용 인력 (명)"><input type="number" min="3" max="100" value={form.staff ?? dailyStaff} onChange={e => set('staff', e.target.value === '' ? null : Number(e.target.value))} required /></Input>
          <Input label="교대 근무 길이 (시간)"><input type="number" min="1" max="12" value={form.shift_hours} onChange={e => set('shift_hours', Number(e.target.value))} required /></Input>
        </div>
        <Disclosure title="차로·폐쇄·차량 분산 설정" extra="form-disclosure">
        <div className="form-grid">
          <Input label="배치안 방식"><select value={form.method} onChange={e => set('method', e.target.value)}>
            <option value="optimized">추천 배치</option><option value="rule">규칙 기반 배치</option></select></Input>
          <Input label="인당 15분 처리 차량"><input type="number" min="1" max="1000" value={form.vehicles_per_staff} onChange={e => set('vehicles_per_staff', Number(e.target.value))} required /></Input>
          <Input label="분산 목표 점유율 (%)"><input type="number" min="50" max="100" value={form.target_percent} onChange={e => set('target_percent', Number(e.target.value))} required /></Input>
          <Input label="유도 응답률 (%)"><input type="number" min="0" max="100" value={form.divert_share} onChange={e => set('divert_share', Number(e.target.value))} required /></Input>
        </div>
        <div className="zone-grid">{gatePlans.map((gate, index) => <fieldset key={gate.name}>
          <legend><MapPin size={14} /> {gate.name}</legend>
          {[['capacity', '기준 수용 대수', 10000], ['closed_spaces', '이용 불가 면수', 10000], ['minimum_staff', '최소 인력', 50],
            ['exit_lanes', '운영 출구 차로', 10], ['extra_exit_lanes', '추가 출차로', 10]].map(([key, label, max]) =>
            <Input key={key} label={label}><input type="number" min="0" max={max} value={gate[key]} onChange={e => change(index, key, Number(e.target.value))} required /></Input>)}
          <Input label="출구 차로당 15분 처리량"><input type="number" min="1" max="1000" value={gate.lane_throughput ?? ''} placeholder="제한 없음"
            onChange={e => change(index, 'lane_throughput', e.target.value === '' ? null : Number(e.target.value))} /></Input>
          <Input label="출입구 전체 15분 출차 처리량"><input type="number" min="1" max="5000" value={gate.gate_exit_capacity ?? ''}
            placeholder="차로별 입력 우선" onChange={e => change(index, 'gate_exit_capacity', e.target.value === '' ? null : Number(e.target.value))} /></Input>
          <Input label="입구 15분 처리 능력"><input type="number" min="1" max="5000" value={gate.entry_capacity ?? ''} placeholder="제한 없음"
            onChange={e => change(index, 'entry_capacity', e.target.value === '' ? null : Number(e.target.value))} /></Input>
          <Input label="시작 시점 주차 차량"><input type="number" min="0" max="10000" value={gate.starting_vehicles ?? ''} placeholder="예측값 사용"
            onChange={e => change(index, 'starting_vehicles', e.target.value === '' ? null : Number(e.target.value))} /></Input>
        </fieldset>)}</div>
        <div className="form-grid">
          <Input label="공연장 인접 출입구"><select value={form.venue_gate} onChange={e => set('venue_gate', e.target.value)}>
            <option value="">공식 일정으로 선택</option>{names.map(name => <option key={name} value={name}>{name}</option>)}</select></Input>
          <Input label="동시 종료 추가 출차 수요 (첫 구간)"><input type="number" min="0" max="3000" value={form.surge_out} onChange={e => set('surge_out', Number(e.target.value))} /></Input>
          <Input label="추가 수요 적용 게이트"><GateSelect gates={names} value={form.surge_gate} set={value => set('surge_gate', value)} all={false} /></Input>
          <Input label="인당 15분 출차 처리 (선택)"><input type="number" min="1" max="1000" value={form.exit_limit_per_staff} placeholder="제한 없음" onChange={e => set('exit_limit_per_staff', e.target.value)} /></Input>
        </div>
        </Disclosure>
        <div className="form-actions">
          <label className="checkbox"><input type="checkbox" checked={form.reroute} onChange={e => set('reroute', e.target.checked)} />빈 자리가 있는 게이트로 신규 차량 분산</label>
          <button className="primary" disabled={paused} type="submit"><Users size={17} />{paused ? '계산 중…' : '배치안 계산'}</button>
        </div>
      </form>
    </Card></Disclosure>}
    {data && <Disclosure title="운영안 비교표와 출입구별 상세 그래프" lazy>
      <Card title="운영안별 상세 결과">
        <Comparison rows={data.comparison} />
        <div className="card-footnote">혼잡 지속은 어느 출입구든 목표 점유율 이상인 시간입니다. 규칙 기반은 가용 인력 전원이 근무하며 15분마다 재배치한다고 가정합니다. 추천 배치안은 입력한 교대 길이와 1시간 단위 재배치를 적용합니다.</div>
      </Card>
      <Card title="잔류 차량 변화" detail="조치 없음과 선택 운영안" action={<GateSelect gates={names} value={chartGate} set={setChartGate} all={false} />}>
        <Trend rows={data.rows.filter(row => row.gate === chartGate)} dual height={240} />
        <div className="chart-footer"><span className="legend"><i />선택 운영안</span><span className="legend muted"><i />조치 없음</span></div>
        <details className="staff-details"><summary>15분별 배치·처리 상세</summary><div className="table-scroll"><table>
          <thead><tr><th>시각</th><th>출입구</th><th>필요 인력</th><th>배치 인력</th><th>예측 입차</th><th>배정 입차</th><th>잔류 차량</th><th>점유율</th><th>미처리 출차</th></tr></thead>
          <tbody>{data.rows.map(row => <tr key={row.time + row.gate}><td>{dateAndTime(row.time)}</td><td>{row.gate}</td><td>{row.need}명</td><td>{row.staff}명</td>
            <td>{number(row.arrivals)}</td><td>{number(row.assigned)}</td><td>{number(row.scenario)}대</td><td>{row.scenario_percent ?? '—'}%</td><td>{number(row.exit_backlog)}대</td></tr>)}</tbody>
        </table></div></details>
      </Card>
    </Disclosure>}
  </>
}

function Departure({ status, day }) {
  const [mode, setMode] = useState('auto')
  const [departAt, setDepartAt] = useState(84)
  const [gate, setGate] = useState('all')
  const tail = useRequest('/api/departure?' + params({ day, gate, revision: status.data_revision, ...(mode === 'manual' ? { slot: departAt } : {}) }))
  const data = tail.data
  return <Card title="공연 후 출차 전망" detail="남은 차량이 출차 시작 때의 10% 이하로 줄어드는 시각" extra="staff-card">
    {tail.error && <Notice danger>{tail.error}</Notice>}
    {tail.loading && !data && <p className="empty">출차 전망을 불러오는 중…</p>}
    {data && <div className="departure-brief">
      <strong>{data.below_ten_percent_at ? `${dateAndTime(data.below_ten_percent_at)} 전후 대부분 출차` : '예측 범위 4시간 안에 대부분 출차하는 시각은 확인하기 어렵습니다'}</strong>
      <span>출차 시작 기준 {time(data.start)}{data.below_ten_percent_at ? ` · 약 ${data.clear_minutes}분 소요` : ''}</span>
    </div>}
    <Disclosure title="출차 기준 시각과 상세 예측" extra="nested-disclosure" lazy>
    <div className="inline-controls">
      <Input label="기준 시각"><select value={mode} onChange={e => setMode(e.target.value)}><option value="auto">마지막 대형 공연 기준 자동</option><option value="manual">직접 선택</option></select></Input>
      {mode === 'manual' && <Input label="출차 시작"><TimeSelect value={departAt} set={setDepartAt} /></Input>}
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
    </div>
    {data && <div className="split inner">
      <div>
        <Trend rows={data.rows} height={220} />
        <div className="context-list">{data.advice.map(text => <div key={text}><AlertTriangle size={16} /><span><strong>{text}</strong></span></div>)}
          {!data.advice.length && <div><Sparkles size={16} /><span><strong>특이 사항 없음</strong></span></div>}</div>
      </div>
      <div className="table-scroll"><table><thead><tr><th>시간</th><th>예상 잔류 차량</th><th>출차</th><th>입차</th></tr></thead>
        <tbody>{data.rows.filter((_, index) => index % 1 === 0).slice(0, 12).map(row => <tr key={row.time}><td>{time(row.time)}</td><td>{number(row.remaining)}대</td>
          <td>{number(row.exits)}</td><td>{number(row.entries)}</td></tr>)}</tbody></table>
        <div className="card-footnote">시작 {time(data.start)} {number(data.initial)}대 → 10% 이하 {data.below_ten_percent_at ? `${time(data.below_ten_percent_at)} (약 ${data.clear_minutes}분 소요)` : '조회 범위에서 미도달'}
          {data.exit_capacity ? ` · 관측 기반 출차 처리 기준 15분 ${number(data.exit_capacity)}대` : ''}</div></div>
    </div>}
    </Disclosure>
  </Card>
}

function ExitGuidance({ data }) {
  const { baseline, plan, settings } = data
  const roadCaps = Object.entries(settings.road_limits)
  const roadLabel = [
    ...roadCaps.map(([gate, limit]) => `${gate} ${number(limit)}대`),
    settings.shared_road_limit && `공통 합류부 ${number(settings.shared_road_limit)}대`,
  ].filter(Boolean).join(' · ')
  return <Card title="출차 차량 유도" detail={`${clockRange(data.start, data.end)} · ${data.basis}`} extra="staff-card exit-guide">
    <div className="effect-grid">
      <div><span>출구 대기 차량 (최대)</span><strong>{number(baseline.peak_waiting)}대 → {number(plan.peak_waiting)}대</strong></div>
      <div><span>이 시간 안에 출차하는 차량</span><strong>{number(baseline.total_exited)}대 → {number(plan.total_exited)}대</strong></div>
      <div><span>다른 출구로 유도할 차량</span><strong>{number(data.diverted)}대</strong></div>
    </div>
    {plan.moves.length ? <ul className="diversion-list exit-routes">{plan.moves.map(move => <li key={move.from + move.to}>
      <strong>{move.from} 쪽 대기 차량을 {move.to} 출차로 안내</strong>
      <span>해당 시간에 약 {number(move.vehicles)}대</span>
      <ul>{move.windows.map(window => <li key={window.start}><time>{clockRange(window.start, window.end)}</time><span>{number(window.vehicles)}대</span></li>)}</ul>
    </li>)}</ul> : <p className="empty">여유 있는 출구로 돌려보낼 구간이 이 조건에서 계산되지 않았습니다.</p>}
    <p className="card-footnote">
      동2문 24시간 · 북2문·남2문 06:00~22:30을 기준으로 계산했습니다. {roadLabel
        ? `도로 15분 처리량 가정 ${roadLabel}. ` : '도로 통과량을 입력하면 합류부 처리 한도도 반영할 수 있습니다. '}
      현장에서 열려 있는 차량 통로와 합류 지점의 여유를 확인한 뒤 안내하세요.
      {' '}<a className="source-link" href="https://www.ksponco.or.kr/olympicpark/menu.es?mid=a20101000000" target="_blank" rel="noreferrer">공식 출구 운영시간</a>
    </p>
  </Card>
}

function ExitGuidancePanel({ status, day }) {
  const url = '/api/egress?' + params({ day, revision: status.data_revision })
  const initial = useRequest(url)
  const [edit, setEdit] = useState(null)
  const [run, setRun] = useState({})
  const data = run.data ?? initial.data
  const form = edit ?? data?.settings
  const update = values => setEdit({ ...form, ...values })
  const numberOrEmpty = value => value === '' ? null : Number(value)
  const recalculate = async event => {
    event.preventDefault()
    setRun(previous => ({ ...previous, pending: true, error: undefined }))
    try {
      const result = await request(url, undefined, {
        ...form, road_limits: Object.fromEntries(Object.entries(form.road_limits).filter(([, limit]) => limit != null)),
      })
      setRun({ data: result })
    } catch (error) {
      setRun(previous => ({ ...previous, pending: false, error: error.message }))
    }
  }
  return <section className="stack" id="exit-guidance" aria-label="출차 차량 유도">
    {initial.error && <Notice danger>{initial.error}</Notice>}
    {initial.loading && !data && <p className="empty" role="status">출차 유도안을 계산하는 중…</p>}
    {data && <>
      <ExitGuidance data={data} />
      <Disclosure title="현장에 열린 출차 동선과 도로 처리량 조정" lazy>
        <form className="scenario-form exit-settings" onSubmit={recalculate}>
          <div className="exit-choices" role="group" aria-label="사용 가능한 출차 연결">
            {data.gates.flatMap(source => data.gates.filter(dest => dest !== source).map(dest => {
              const retained = form.routes.filter(([a, b]) => a !== source || b !== dest)
              return <label className="checkbox" key={source + dest}>
                <input type="checkbox" checked={retained.length !== form.routes.length}
                  onChange={e => update({ routes: e.target.checked ? [...retained, [source, dest]] : retained })} />
                {source} → {dest}
              </label>
            }))}
          </div>
          <div className="form-grid">
            {data.gates.map(gate => <Input label={`${gate} 앞 도로 (15분당 대수)`} key={gate}>
              <input type="number" min="1" max="5000" placeholder="미입력"
                value={form.road_limits[gate] ?? ''} onChange={e => update({ road_limits: { ...form.road_limits, [gate]: numberOrEmpty(e.target.value) } })} />
            </Input>)}
            <Input label="공통 합류부 (15분당 대수)"><input type="number" min="1" max="5000" placeholder="해당 시 입력"
              value={form.shared_road_limit ?? ''} onChange={e => update({ shared_road_limit: numberOrEmpty(e.target.value) })} /></Input>
            <Input label="운영 중인 출구의 유도 비율 (%)"><input type="number" min="0" max="100" required
              value={form.share_percent ?? ''} onChange={e => update({ share_percent: numberOrEmpty(e.target.value) })} /></Input>
          </div>
          <p className="muted">같은 도로 합류부를 쓰는 경우 전체 처리량을 입력하면, 다른 출구로 유도해도 이 한도를 넘기지 않습니다.</p>
          {run.error && <Notice danger>{run.error}</Notice>}
          <button className="primary" type="submit" disabled={run.pending}>{run.pending ? '계산 중…' : '출차 유도안 다시 계산'}</button>
        </form>
      </Disclosure>
    </>}
  </section>
}

function ParkingBenchmark() {
  const { data, error } = useRequest('/api/parking-benchmark')
  const vehicles = value => value == null ? '—' : number(value) + '대'
  const offline = data?.offline_evaluation
  return <Card title="공식 사이트 동시 예측 비교"
    detail="같은 대상 시각의 예측을 미리 저장하고, 대상 시각 전후 2분의 공식 실측과 비교합니다."
    action={data?.source && <a className="text-button" href={data.source} target="_blank" rel="noreferrer">공식 사이트 <ChevronRight size={15} /></a>}>
    {error && <Notice danger>{error}</Notice>}
    {data && <>
      {data.collecting
        ? <div className="card-footnote">최근 {data.lookback_days}일 동시 예측 {number(data.captured_targets)}개 시각 · 실측 확보 {number(data.observed_targets)}개 시각</div>
        : <Notice>비교를 저장하려면 단기 예측 모델과 PostgreSQL이 필요합니다.</Notice>}
      <div className="table-scroll"><table><thead><tr><th>예측 앞 시간</th><th>비교 표본</th><th>{'우리 MAE'}</th><th>{'공식 MAE'}</th><th>직전 관측 유지 오차</th></tr></thead>
        <tbody>{data.scores.map(row => <tr key={row.horizon_minutes}><td>{row.horizon_minutes}분 (±8분)</td><td>{number(row.samples)}건</td>
          <td>{vehicles(row.our_total)}</td><td>{vehicles(row.official_total)}</td><td>{vehicles(row.persistence)}</td></tr>)}</tbody></table></div>
      {data.rows.length > 0 && <div className="table-scroll"><table><thead><tr><th>대상 시각</th><th>수집 시각</th><th>{'우리 예측'}</th><th>{'공식 예측'}</th><th>{'공식 실측'}</th></tr></thead>
        <tbody>{data.rows.map(row => <tr key={row.target_at}><td>{dateAndTime(row.target_at)}</td><td>{dateAndTime(row.captured_at)}</td>
          <td>{vehicles(row.our_total)}</td><td>{`${number(row.official_percent)}% (약 ${vehicles(row.official_total)})`}</td>
          <td>{row.observed == null ? '미확인' : vehicles(row.observed)}</td></tr>)}</tbody></table></div>}
      <div className="card-footnote">{'공식 예상 대수는 사이트가 표시한 점유율을 기준 주차대수로 환산합니다. 대상 시각마다 각 예측 구간에 가장 가까운 수집 건을 비교합니다.'}</div>
      {offline && <details className="card-footnote">
        <summary>{'공개 실측 로그의 별도 테스트 점수'}</summary>
        <p>관측 {number(offline.raw_observations)}건 · 학습 {offline.partition.train.count}일 · 검증 {offline.partition.validation.count}일 · 테스트 {offline.partition.test.count}일 ({offline.partition.test.start}~{offline.partition.test.end})</p>
        <div className="table-scroll"><table><thead><tr><th>예측 앞 시간</th><th>테스트 표본</th><th>우리 MAE</th><th>직전 실측 유지 MAE</th></tr></thead>
          <tbody>{Object.entries(offline.horizons).map(([minutes, row]) => <tr key={minutes}><td>{minutes}분</td>
            <td>{number(row.test[row.selected].samples)}건</td><td>{vehicles(row.test[row.selected].mae)}</td><td>{vehicles(row.test.persistence.mae)}</td></tr>)}</tbody></table></div>
      </details>}
    </>}
  </Card>
}

function Reports({ status, day }) {
  const [mode, setMode] = useState('actual')
  const [kind, setKind] = useState('weekly')
  const latestWeek = status.final_training_end && addDay(status.final_training_end, -6)
  const [start, setStart] = useState(latestWeek || day)
  const [gate, setGate] = useState('all')
  const spec = { daily: [1, 'daily'], weekly: [7, 'daily'], month: [31, 'daily'], monthly: [365, 'monthly'] }[kind]
  const query = '/api/history?' + params({ start: kind === 'monthly' ? (status.final_training_start || start) : start, days: mode === 'forecast' ? Math.min(spec[0], 31) : spec[0], gate, mode, period: mode === 'forecast' ? 'daily' : spec[1] })
  const state = useRequest(query)
  const factors = useRequest('/api/factors')
  const outlook = useRequest('/api/outlook?' + params({ start: status.today, days: 14 }))
  const operation = useRequest('/api/recommendation?' + params({ day }))
  const data = state.data
  return <>
    <div className="filters staff-filters">
      <Input label="보고서 종류"><select value={mode} onChange={e => {
        setMode(e.target.value)
        setStart(e.target.value === 'forecast' ? day : latestWeek || day)
        if (kind === 'monthly') setKind('weekly')
      }}>
        <option value="actual">{'관측 보고서'}</option><option value="forecast">예측 보고서</option></select></Input>
      <Input label="기간"><select value={kind} onChange={e => setKind(e.target.value)}>
        <option value="daily">일간</option><option value="weekly">주간</option><option value="month">31일</option>
        {mode === 'actual' && <option value="monthly">월간 (연간 월별)</option>}</select></Input>
      {kind !== 'monthly' && <Input label="시작 날짜"><DateField value={start} set={setStart} options={mode === 'forecast' ? STATIC_DATES : STATIC_REPORT_DATES} /></Input>}
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
    </div>
    <Card title={kind === 'monthly' ? '월간 주차 현황' : '일별 주차 현황'} detail={data ? `${mode === 'actual' ? '실제 입출차 기록' : '예상 입출차'} · ${data.available_days}일` : ''}
      extra="staff-card" action={data && !state.loading && <a className="primary" href={apiHref(query + '&download=true')} download><ArrowDownToLine size={16} />CSV 저장</a>}>
      {state.error && <Notice danger>{state.error}</Notice>}
      {state.loading && <p className="empty" role="status">보고서를 불러오는 중…</p>}
      {data && (data.period === 'monthly'
        ? <div className="table-scroll"><table><thead><tr><th>월</th><th>집계일</th><th>입차</th><th>출차</th><th>가장 붐빈 시각</th><th>혼잡일</th></tr></thead>
          <tbody>{data.rows.map(row => <tr key={row.date}><td>{row.date}</td><td>{row.days}일</td><td>{number(row.entry_total)}</td><td>{number(row.exit_total)}</td>
            <td>{dateAndTime(row.peak_time)}</td><td>{row.busy_days}일</td></tr>)}</tbody></table></div>
        : <div className="table-scroll"><table><thead><tr><th>날짜</th><th>입차</th><th>출차</th><th>가장 붐빈 시각</th><th>만차 시작</th></tr></thead>
          <tbody>{data.rows.map(row => <tr key={row.date}><td>{row.date} ({weekdayName(row.date)})</td><td>{number(row.entry_total)}</td><td>{number(row.exit_total)}</td>
            <td>{row.peak_time ? time(row.peak_time) : '관측 없음'}</td><td>{row.full_at ? time(row.full_at) : '—'}</td></tr>)}</tbody></table></div>)}
    </Card>
    <Card title="향후 행사 대비" detail="앞으로 14일 중 혼잡이 예상되는 날" extra="staff-card">
        {outlook.error && <Notice danger>{outlook.error}</Notice>}
        {outlook.data && <div className="context-list">{outlook.data.days.filter(row => row.level !== '보통').slice(0, 8).map(row => <div key={row.date}><AlertTriangle size={16} /><span>
          <strong>{row.date.slice(5)} ({weekdayName(row.date)}) · {time(row.worst.peak_time)} 전후 {levelLabel(row)}</strong>
          <small>{row.events.length ? row.events.map(event => `${event.venue} ${time(event.start)}`).join(', ') : '공연 없음'} · 안내 인력과 인접 출입구 유도 준비</small>
        </span></div>)}{!outlook.data.days.some(row => row.level !== '보통') && <div><Sparkles size={16} /><span><strong>혼잡 기준을 넘는 날이 예상되지 않습니다.</strong></span></div>}</div>}
    </Card>
    <Disclosure title="혼잡 발생일과 운영안 상세" lazy>
      <Card title={`주요 혼잡 발생일 (${status.history.year})`} detail="출입구 최대 점유율 상위 10일">
        {factors.data && <div className="table-scroll"><table><thead><tr><th>날짜</th><th>출입구</th><th>최대 점유율</th><th>입차</th><th>공연 관람객</th><th>동시 공연</th></tr></thead>
          <tbody>{factors.data.top_days.map(row => <tr key={row.date}><td>{row.date} ({weekdayName(row.date)})</td><td>{row.gate || '—'}</td><td><Chip percent={row.peak_percent} thresholds={status.thresholds} /></td>
            <td>{number(row.entries)}대</td><td>{row.audience == null ? '자료 없음' : `${number(row.audience)}명`}</td><td>{row.shows}개</td></tr>)}</tbody></table></div>}
      </Card>
      {operation.data && <Card title="행사 대비 운영안 비교" detail={`${day} ${time(operation.data.start)}~${time(operation.data.end)} · 예상 수요로 계산`}>
        <Comparison rows={operation.data.comparison} />
      </Card>}
    </Disclosure>
    <Disclosure title="공식 사이트 예측과 비교" lazy><ParkingBenchmark /></Disclosure>
    <Disclosure title="공개 주차 통계와 시설 자료" lazy><PublicEvidence status={status} /></Disclosure>
  </>
}

function PublicEvidence({ status }) {
  const { data, error } = useRequest('/api/evidence')
  if (error) return <Notice danger>{error}</Notice>
  if (!data) return null
  const years = [...new Set(data.monthly.map(row => row.year))]
  const trend = Array.from({ length: 12 }, (_, i) => {
    const rows = data.monthly.filter(row => row.month === i + 1)
    return { month: `${i + 1}월`, ...Object.fromEntries(rows.map(row => [String(row.year), row.vehicles])) }
  })
  return <>
    {years.length > 0 && <Card title="공식 월별 주차 통계" detail="올림픽공원 월별 공개 통계 (집계 범위가 입출차 기록과 다릅니다)"
      action={<a className="text-button" href="https://www.data.go.kr/data/15131671/fileData.do" target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="chart" style={{ height: 218 }} role="img" aria-label="연도별 월별 주차 대수 비교">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={trend} margin={{ top: 10, right: 15, bottom: 5, left: 10 }}>
            <CartesianGrid vertical={false} stroke="#e8eef5" strokeDasharray="4 4" />
            <XAxis dataKey="month" tickLine={false} axisLine={false} tick={axisTick} />
            <YAxis tickLine={false} axisLine={false} tick={axisTick} width={60} tickFormatter={number} />
            <Tooltip formatter={(value, key) => [`${number(value)}대`, `${key}년`]} />
            {years.map((year, index) => <Line key={year} dataKey={String(year)} type="linear" stroke={['#8799af', '#008975', '#1565d8'][index % 3]}
              dot={false} strokeWidth={index === years.length - 1 ? 2.7 : 1.8} isAnimationActive={false} />)}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="chart-footer comparison-legend">{years.map((year, index) => <span className="legend" key={year}>
        <i style={{ background: ['#8799af', '#008975', '#1565d8'][index % 3] }} />{year}년 {number(data.monthly.filter(row => row.year === year).reduce((sum, row) => sum + row.vehicles, 0))}대</span>)}</div>
    </Card>}
    {data.congestion_zones.length > 0 && <Card title="주차장별 혼잡 등급 기록" detail="공개 기록에 등급이 등록된 횟수 (불규칙 기록)"
      action={<a className="text-button" href="https://www.data.go.kr/data/15164156/fileData.do" target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="table-scroll"><table><thead><tr><th>주차장</th><th>원활</th><th>혼잡</th><th>만차</th></tr></thead>
        <tbody>{[...data.congestion_zones].sort((a, b) => b.full - a.full).map(row => <tr key={row.zone}><td>{row.zone}</td><td>{row.clear}건</td><td>{row.busy}건</td><td>{row.full}건</td></tr>)}</tbody></table></div>
    </Card>}
    {data.facilities.length > 0 && <Card title="공식 주차구역과 주차 가능 대수"
      detail="올림픽공원 주차 안내 기준입니다. 여러 출입구에서 같은 주차구역을 이용할 수 있습니다."
      action={data.facility_source && <a className="text-button" href={data.facility_source} target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="table-scroll"><table><thead><tr><th>주차구역</th><th>인근 시설</th><th>안내 대수</th><th>대표 출입구</th></tr></thead>
        <tbody>{data.facilities.map(row => <tr key={row.zone}><td>{row.zone}</td><td>{row.venue}</td>
          <td>{number(row.capacity)}대</td><td>{row.gate}</td></tr>)}</tbody></table></div>
    </Card>}
    {data.rental.length > 0 && <Card title={`${status.history.year}년 공연장별 대관 인원`} detail="대관 CSV의 신청·정산 인원 중앙값입니다. 집계에는 값이 있는 기록만 들어갑니다.">
      <div className="table-scroll"><table><thead><tr><th>시설</th><th>대관 기록</th><th>신청 인원</th><th>정산 인원</th></tr></thead>
        <tbody>{data.rental.map(row => <tr key={row.venue}><td>{row.venue}</td><td>{number(row.records)}건</td>
          <td>{row.requested == null ? '—' : `${number(row.requested)}명 (${number(row.requested_count)}건)`}</td>
          <td>{row.settled == null ? '—' : `${number(row.settled)}명 (${number(row.settled_count)}건)`}</td></tr>)}</tbody></table></div>
    </Card>}
  </>
}

// ----- 데이터 상태 -----
function DataStatus({ status }) {
  const history = status.history
  const events = status.events
  const market = status.quality?.source === 'market'
  const useGateTotals = market
  const qualityBasis = market ? `월별 CSV ${status.quality.market_days}일 · 일괄 표본 ${status.quality.sample_days.length}일 보완` :
    status.quality ? `API 보고 ${number(status.quality.reported_total)}건` : ''
  const sources = [
    [market ? '올림픽공원 차량 이용현황 월별 CSV' : '올림픽공원 2025 입출차정보 (15159093)', `${number(history.year_rows ?? history.raw_rows)}행 · ${history.start} ~ ${history.end}`, '출입구별 15분 입차·출차·잔류 차량과 관측 처리량'],
    ['차량입출차·공연·날씨 연계 데이터 (15164822)', `${number(events.linked_hours)}시간 · 공연일 ${events.linked_event_days}일`, '시간별 공연명·관람객 수 → 이전 관측에 기반한 시설 및 공연별 규모 추정'],
    ['서울 관측 및 올림픽공원 기상 예보', `관측 ${number(status.weather?.observations)}시간 · 과거 예보 ${number(status.weather?.historical_forecasts)}행`, '기온·강수량·습도·풍속. 예측에는 발행 시점에 사용 가능한 예보만 반영'],
    ['공식 공연 캘린더 (올림픽공원 누리집)', `${number(events.calendar_events)}건 · 연계 공연 ${events.matched_shows}개 대조`, '공연장·회차 시각 → 예측 기간 공연 변수, 공연장별 관람객 추정'],
    ['주차장 혼잡도 정보 (15164156)', status.congestion ? `${number(status.congestion.records)}행` : '원본 대기', 'P구역별 원활·혼잡·만차 등록 기록 (보고서 참고)'],
    ['월별 주차현황 (15131671)', '보고서 참고', '공식 월별 주차대수 비교'],
    ['실시간 주차현황 (15168686)', '1분 갱신', '동2·남2·북2 관측 합계. 출입구별 15분 재차량은 입차 게이트 기준 추정'],
    ['공휴일', `${status.holidays}일`, '관공서 공휴일 규정에 따른 달력 (외부 API 미사용)'],
  ]
  const lanes = status.lanes?.exit || {}
  const throughput = status.gate_throughput?.exit || {}
  return <>
    <div className="stats">
      <Stat icon={Database} label="입출차 기록 (수신)" value={history.year_rows ?? history.raw_rows} unit="행" detail={qualityBasis || (history.start ? `${history.start} ~ ${history.end}` : '—')} />
      <Stat icon={CalendarDays} label="학습 날짜" value={status.final_training_days} unit="일" tone="green" detail={history.full_year ? `${history.year}년 전체` : `연간 ${history.calendar_days}일 중 사용한 관측일`} />
      <Stat icon={GitFork} label="입출구 상이 차량" value={history.different_gates} unit="건" tone="violet" detail="입구와 출구가 다른 기록" />
      <Stat icon={Users} label="평가 기간" value={status.validation_dates.length} unit="일" tone="amber" detail={`${status.validation_dates[0]} ~ ${status.validation_dates.at(-1)}`} />
    </div>
    <Card title="사용한 공개데이터" detail={`${'공개자료와 현재 불러온 범위'} · 저장소 ${status.database ?? '파일'}`}>
      <div className="table-scroll"><table><thead><tr><th>데이터</th><th>현재 상태</th><th>활용</th></tr></thead>
        <tbody>{sources.map(row => <tr key={row[0]}>{row.map(value => <td key={value} className="wrap">{value}</td>)}</tr>)}</tbody></table></div>
    </Card>
    <div className="split even">
      <Card title={`${history.year}년 학습 범위`} detail={market ? qualityBasis : status.quality
        ? `API 보고 ${number(status.quality.reported_total)}건 중 ${number(status.quality.records)}건 수신 · 기록 ID로 완전성을 확인한 ${status.quality.complete_days}일만 학습`
        : history.full_year ? `달력 전체 ${history.calendar_days}일` : `${history.missing_days.length}일 미확인`}>
        <div className="table-scroll"><table><thead><tr><th>월</th><th>수신 기록</th><th>관측일</th><th>학습일</th><th>판정</th></tr></thead>
          <tbody>{Array.from({ length: 12 }, (_, i) => {
            const month = `${history.year}-${String(i + 1).padStart(2, '0')}`
            const row = status.quality?.months.find(item => item.month === month)
            return <tr key={month}><td>{month}</td><td>{row ? number(row.records) : '—'}</td><td>{row ? `${row.observed_days}일` : '—'}</td>
              <td>{history.monthly_days[month] || 0}일</td><td className="wrap">{row?.reason || '—'}</td></tr>
          })}</tbody></table></div>
        <div className="card-footnote">{market ? '파일명과 실제 입차일을 대조하고 중복 날짜를 제거했습니다. 월별 파일에 없는 12월 일부는 일괄 표본으로 보완했습니다.' : status.quality
          ? '기록 ID가 앞뒤 달과 이어지는지 확인하고, 시각 순으로 정렬된 달은 빠진 구간의 날짜를 제외합니다.'
          : '연간 품질 보고서가 없습니다. 위 표의 학습일은 현재 파일에서 확인한 범위입니다.'}
          {' '}출차 시각 누락·역전 {number(history.missing_or_invalid_exit)}건 · 주차 시간 중앙값 {history.stay_minutes?.median}분 (90% {history.stay_minutes?.p90}분)</div>
      </Card>
      <Card title={useGateTotals ? '출입구별 15분 출차량' : '출구 차로별 15분 처리량'} detail={`${history.year}년 관측 · 상위 10개 구간 평균을 시뮬레이션 처리량 기본값으로 사용`}>
        <div className="table-scroll"><table><thead><tr><th>출입구</th>{!useGateTotals && <th>차로</th>}<th>95%</th><th>99%</th><th>상위 10개 평균</th></tr></thead>
          <tbody>{status.main_gates.flatMap(gate => (useGateTotals ? [throughput[gate]].filter(Boolean) : lanes[gate] || []).map(lane => <tr key={gate + (lane.lane || '')}><td>{gate}</td>{!useGateTotals && <td>{lane.lane}</td>}
            <td>{lane.p95}대</td><td>{lane.p99}대</td><td>{lane.peak}대</td></tr>))}</tbody></table></div>
      </Card>
    </div>
    <Card title="공연 변수 구성" detail={events.calibration.matched_show_days
      ? `연계 데이터 공연 표시는 회차 시작 ${-events.calibration.offset_hours}시간 전부터 ${events.calibration.block_hours}시간 (캘린더 ${events.calibration.matched_show_days}개 회차로 확인)`
      : '공식 공연 일정에서 회차 시각을 사용합니다. 관람객 추정에는 공연 연계 파일이 필요합니다.'}>
      <div className="table-scroll"><table><thead><tr><th>공연장</th><th>인근 출입구</th><th>공연당 관람객 중앙값</th></tr></thead>
        <tbody>{Object.entries(events.venue_audience).map(([venue, value]) => <tr key={venue}><td>{venue}</td>
          <td>{({ 'KSPO DOME': '북2문', '티켓링크 라이브 아레나': '동2문', '올림픽홀': '동2문', '우리금융아트홀': '남2문', '88잔디마당': '남2문' })[venue] || '—'}</td><td>{number(value)}명</td></tr>)}</tbody></table></div>
      <div className="card-footnote">모델 입력 {status.features.length}개: {[...new Set(status.features.map(item => item.group))].join(' · ')}</div>
    </Card>
  </>
}

function StaffUpdates({ applied, openDate }) {
  const [reload, refresh] = useState(0)
  const [eventResult, setEventResult] = useState({})
  const [upload, setUpload] = useState({})
  const [file, setFile] = useState(null)
  const state = useRequest('/api/staff-data?' + params({ reload }))
  const data = state.data
  const job = upload.job?.file === data?.job?.file ? data?.job : upload.job ?? data?.job
  useEffect(() => {
    if (data) applied(data.revision)
  }, [data, applied])
  useEffect(() => {
    if (job?.state !== 'training') return
    const timer = setInterval(() => refresh(value => value + 1), 2500)
    return () => clearInterval(timer)
  }, [job?.state])
  const saveEvent = async event => {
    event.preventDefault()
    const form = event.currentTarget
    const values = Object.fromEntries(new FormData(form))
    setEventResult({ saving: true })
    try {
      const result = await request('/api/staff-data/events', undefined, {
        ...values, audience: values.audience === '' ? null : Number(values.audience),
      })
      setEventResult({ data: result.event })
      form.reset()
      refresh(value => value + 1)
    } catch (error) { setEventResult({ error: error.message }) }
  }
  const sendHistory = async event => {
    event.preventDefault()
    if (offline()) { setUpload({ error: STATIC_NOTICE }); return }
    if (!file) return
    const form = event.currentTarget
    setUpload({ sending: true })
    try {
      const result = await fetch('/api/staff-data/history', { method: 'POST', body: file, headers: { 'Content-Type': 'text/csv' } })
      const body = await result.json()
      if (!result.ok) throw new Error(body.detail || '파일을 저장할 수 없습니다.')
      setUpload({ job: body.job })
      setFile(null)
      form.reset()
      refresh(value => value + 1)
    } catch (error) { setUpload({ error: error.message }) }
  }
  return <>
    {state.error && <Notice danger>{state.error}</Notice>}
    <div className="workbench-grid upload-grid">
      <Card title="공연 일정 등록" detail="저장하면 이 날짜의 주차 전망과 배치안을 다시 계산합니다." extra="staff-card">
        <form className="scenario-form upload-form" onSubmit={saveEvent}>
          <Input label="행사명"><input name="name" maxLength={160} required placeholder="예시  주말 공연명" /></Input>
          <Input label="공연장"><select name="venue" required defaultValue="">
            <option value="" disabled>공연장을 선택하세요</option>
            {data?.venues.map(venue => <option key={venue}>{venue}</option>)}
          </select></Input>
          <div className="upload-fields">
            <Input label="시작 날짜와 시각"><input name="start" type="datetime-local" required /></Input>
            <Input label="종료 날짜와 시각"><input name="end" type="datetime-local" required /></Input>
          </div>
          <Input label="예상 관람객 (선택)"><input name="audience" type="number" min="0" max="100000" placeholder="인원을 알면 입력하세요" /></Input>
          <button className="primary" type="submit" disabled={eventResult.saving || !data}><CalendarDays size={17} />{eventResult.saving ? '등록 중…' : '공연 일정 등록'}</button>
          {eventResult.error && <Notice danger>{eventResult.error}</Notice>}
          {eventResult.data && <div className="upload-feedback" role="status"><strong>{eventResult.data.name} 예측에 반영됨</strong>
            <button className="text-button" type="button" onClick={() => openDate(eventResult.data.start.slice(0, 10))}>반영된 혼잡 일정 보기 <ChevronRight size={15} /></button></div>}
        </form>
      </Card>
      <Card title="과거 입출차 기록 추가" detail="완료된 날짜의 기록을 올리면 자동으로 다시 학습합니다." extra="staff-card">
        <form className="scenario-form upload-form" onSubmit={sendHistory}>
          <Input label="입출차 CSV"><input type="file" accept=".csv,text/csv" required onChange={event => setFile(event.target.files[0] ?? null)} /></Input>
          <p className="upload-help">이미 반영된 날짜와 겹치지 않는 전체 일자 기록을 올려 주세요. 파일당 {data?.max_upload_mb ?? 32}MB까지 올릴 수 있습니다.</p>
          <a className="text-button csv-template" href="data:text/csv;charset=utf-8,%EF%BB%BFentry_gate%2Centry_at%2Cexit_gate%2Cexit_at%0D%0A" download="parking-upload-template.csv">
            <ArrowDownToLine size={16} />입출차 CSV 양식
          </a>
          <button className="primary" type="submit" disabled={!file || upload.sending || job?.state === 'training'}><Upload size={17} />
            {upload.sending ? '확인 중…' : job?.state === 'training' ? '학습 중…' : '기록 올리고 학습 시작'}</button>
          {upload.error && <Notice danger>{upload.error}</Notice>}
          {job && <div className={`upload-feedback ${job.state}`} role="status">
            <strong>{job.state === 'training' ? '입출차 모델 다시 학습 중' : job.state === 'applied' ? '재학습 완료 · 새 예측 반영됨' : '입출차 기록 적용 실패'}</strong>
            <p>{job.start}~{job.end} · {number(job.rows)}건</p>
            {job.state === 'training' && <p>학습이 끝날 때까지 기존 예측을 사용할 수 있습니다.</p>}
            {job.error && <p>{job.error}</p>}
          </div>}
        </form>
      </Card>
    </div>
    {Boolean(data?.events.length) && <Card title="담당자가 등록한 공연" extra="staff-card">
      <EventSchedule events={[...data.events].sort((a, b) => a.start.localeCompare(b.start))} showDate />
    </Card>}
  </>
}

function App() {
  const [view, setView] = useState(() => Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
  const [settings, setSettings] = useState(() => {
    const supplied = new URLSearchParams(location.search).get('date')
    const date = supplied && /^\d{4}-\d{2}-\d{2}$/.test(supplied) && !Number.isNaN(Date.parse(supplied))
      && addDay(supplied, 0) === supplied && (!offline() || STATIC_DATES.includes(supplied)) ? supplied : isoDay()
    return { date, days: 1, interval: '30', gate: 'all', method: 'recommended' }
  })
  const [revision, setRevision] = useState(0)
  const [, setFallback] = useState(false)
  useEffect(() => {  // 온라인 서버가 응답하지 않아 미리 계산한 결과로 바뀌면 화면을 다시 그린다.
    const switched = () => setFallback(true)
    window.addEventListener('api-fallback', switched)
    return () => window.removeEventListener('api-fallback', switched)
  }, [])
  const status = useRequest('/api/status?' + params({ revision }))
  useEffect(() => {
    if (offline()) return
    const controller = new AbortController()
    const start = () => request('/api/staff-data/revision', controller.signal).then(data => setRevision(data.revision)).catch(() => {})
    const timer = setInterval(start, 10_000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [])
  useEffect(() => {
    const update = () => setView(Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const navigate = next => {
    if (next === 'overview') setSettings(old => ({ ...old, date: status.data?.today || isoDay() }))
    location.hash = next
    setView(next)
    window.scrollTo(0, 0)
  }
  const change = updates => setSettings(old => ({ ...old, ...updates }))
  const dated = ['overview', 'factors', 'operations'].includes(view)
  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href="#overview" onClick={() => navigate('overview')}><span className="brand-icon"><ParkingSquare size={26} strokeWidth={1.9} /></span>
        <span>올림픽공원 <small>주차 운영</small></span></a>
      <nav aria-label="주차 운영 메뉴">
        <div className="primary-nav">
          {NAV.map(([id, label, Icon]) => <a href={`#${id}`} key={id} onClick={() => navigate(id)} aria-current={view === id ? 'page' : undefined}>
            <Icon size={19} strokeWidth={1.8} aria-hidden="true" />{label}</a>)}
        </div>
        <details className="analysis-nav" open={ANALYSIS_NAV.some(([id]) => id === view)}>
          <summary><BarChart3 size={17} aria-hidden="true" /> 분석·데이터 <ChevronDown size={15} aria-hidden="true" /></summary>
          <div>{ANALYSIS_NAV.map(([id, label, Icon]) => <a href={`#${id}`} key={id} onClick={() => navigate(id)} aria-current={view === id ? 'page' : undefined}>
            <Icon size={16} strokeWidth={1.8} aria-hidden="true" />{label}</a>)}</div>
        </details>
      </nav>
      <div className="side-foot">한국체육산업개발 · 업무 참고용</div>
    </aside>
    <div className="body">
      <main>
        <header className="page-title"><div><h1>{view === 'overview' && status.data && settings.date !== status.data.today ? '선택일 운영' : TITLES[view]}</h1><p>{SUBTITLES[view]}</p></div>
          <div className="page-date">{dated
            ? <DateField label="작업 기준일" value={settings.date} set={date => change({ date })} />
            : <><CalendarDays size={17} aria-hidden="true" /><span>{view === 'forecast' ? workDate(settings.date) : status.data?.today || settings.date}</span></>}</div>
        </header>
        {offline() && <Notice>{LIVE_API ? '온라인 서버가 응답하지 않아 미리 계산한 결과를 보여줍니다. ' : '배포판 · '}예측은 2025년 실제 입출차 기록과 공연·날씨 자료로 {workDate(STATIC_ISSUED)} {time(STATIC_NOW)}에 발행해 {workDate(STATIC_LAST)}까지 미리 계산한 값입니다.
          실시간 주차 합계, 조건을 바꾼 재계산, 자료 등록은 {LIVE_API ? '잠시 뒤 새로고침하거나 ' : ''}<a className="source-link" href="https://github.com/inozosa/kospo#실행" target="_blank" rel="noreferrer">로컬 실행판</a>에서 이용할 수 있습니다.</Notice>}
        {status.error && <Notice danger>{status.error}</Notice>}
        {status.loading && <p className="empty" role="status">운영 데이터를 불러오는 중…</p>}
        {status.data && <>
          {view === 'overview' && <Overview key={settings.date} status={status.data} day={settings.date} navigate={navigate} />}
          {view === 'forecast' && <ForecastPanel status={status.data} settings={settings} change={change} navigate={navigate} />}
          {view === 'factors' && <Factors status={status.data} day={settings.date} />}
          {view === 'evaluation' && <Evaluation status={status.data} />}
          {view === 'operations' && <Operations key={settings.date} status={status.data} day={settings.date} applied={setRevision} />}
          {view === 'reports' && <Reports status={status.data} day={settings.date} />}
          {view === 'uploads' && <StaffUpdates applied={setRevision} openDate={date => { change({ date, days: 1 }); navigate('forecast') }} />}
          {view === 'data' && <DataStatus status={status.data} />}
        </>}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>)
