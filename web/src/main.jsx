import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, AlertTriangle, ArrowDownToLine, ArrowDownRight, ArrowRight, ArrowUpRight, BarChart3, CalendarDays,
  ChevronRight, ClipboardList, Database, Gauge, GitFork, LayoutDashboard, MapPin, ParkingSquare,
  Radio, SlidersHorizontal, Sparkles, Users,
} from 'lucide-react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import './styles.css'

const NAV = [
  ['overview', '운영 현황', LayoutDashboard], ['forecast', 'AI 예측', Activity],
  ['factors', '혼잡 요인 분석', GitFork], ['evaluation', '모델 평가', BarChart3],
  ['operations', '운영 의사결정', SlidersHorizontal], ['reports', '보고서', ClipboardList], ['data', '데이터 상태', Database],
]
const TITLES = Object.fromEntries(NAV.map(([key, title]) => [key, title]))
const SUBTITLES = {
  overview: '오늘의 혼잡 전망, 공연 일정, 영향 요인과 추천 운영안을 한 화면에서 확인합니다.',
  forecast: '15분·30분·1시간 단위로 출입구별 입차·출차·잔류 차량과 점유율을 예측합니다.',
  factors: 'SHAP 기여도와 2025년 실적 비교로 혼잡이 커지는 조건을 확인합니다.',
  evaluation: '학습 뒤 기간을 1일 전·7일 전 예측으로 평가하고 기준 방식과 비교합니다.',
  operations: '인력 교대 배치와 차량 분산을 최적화하고 운영안별 결과를 비교합니다.',
  reports: '일간·주간·월간 현황과 향후 행사 대비 운영 계획을 정리합니다.',
  data: '학습에 쓴 한국체육산업개발 공개데이터와 처리 결과를 확인합니다.',
}
const LABEL = { entries: '입차', exits: '출차', remaining: '잔류 차량', percent: '점유율' }
const METHODS = { recommended: '평가 결과로 선택', ai: 'AI 모델', previous_day: '전일 기준', previous_week: '전주 기준' }
const number = value => value == null || Number.isNaN(value) ? '—' : new Intl.NumberFormat('ko-KR').format(value)
const time = value => value?.slice(11, 16) || '—'
const dateAndTime = value => value ? `${value.slice(5, 10).replace('-', '/')} ${time(value)}` : '—'
const isoDay = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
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

async function request(url, signal, body) {
  const res = await fetch(url, body
    ? { signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
    : { signal })
  const data = await res.json()
  if (!res.ok) throw new Error(Array.isArray(data.detail)
    ? data.detail.map(item => item.msg.replace('Value error, ', '')).join(' ')
    : data.detail || '서버 응답을 확인할 수 없습니다.')
  return data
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

function Input({ label, children }) {
  return <label className="input"><span>{label}</span>{children}</label>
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
    <th>출입구</th><th>최대 점유율</th><th>최대 잔류</th><th>혼잡 구간 (시작~해소)</th><th>만차 예상</th><th>입차 · 집중</th><th>출차 · 집중</th>
  </tr></thead><tbody>
    {rows.map(row => <tr key={row.gate}>
      <td>{setGate ? <button className="table-link" onClick={() => setGate(row.gate)}><MapPin size={14} />{row.gate}</button> : row.gate}</td>
      <td><Chip percent={row.peak_percent} thresholds={thresholds} /></td>
      <td>{number(row.peak_remaining)}대 · {data.days > 1 ? dateAndTime(row.peak_time) : time(row.peak_time)}</td>
      <td>{windowText(row.busy_windows)}</td>
      <td>{row.full_at ? <Chip percent={100} thresholds={thresholds}>{dateAndTime(row.full_at)}</Chip> : '—'}</td>
      <td>{number(row.entry_total)}대 · {time(row.peak_entry_time)}</td>
      <td>{number(row.exit_total)}대 · {time(row.peak_exit_time)}</td>
    </tr>)}
  </tbody></table></div>
}

function ShiftTable({ shifts, crews }) {
  if (!shifts?.length) return <p className="empty">배치할 인력이 없습니다.</p>
  return <>
    <div className="table-scroll"><table><thead><tr><th>출입구</th><th>추천 인력</th><th>배치 시간</th></tr></thead>
      <tbody>{shifts.map(row => <tr key={row.gate + row.start + row.staff}><td>{row.gate}</td><td>{row.staff}명</td>
        <td>{time(row.start)}~{time(row.end)}</td></tr>)}</tbody></table></div>
    {crews?.length > 0 && <div className="card-footnote">근무조 · {crews.map(crew => `${time(crew.start)}~${time(crew.end)} ${crew.staff}명`).join(' · ')}</div>}
  </>
}

function Comparison({ rows }) {
  return <div className="table-scroll"><table><thead><tr><th>운영안</th><th>최대 점유율</th><th>혼잡 지속</th><th>점유율 불균형</th>
    <th>초과 차량</th><th>미처리 출차</th><th>인력 부족</th><th>투입 인시</th><th>이동 차량</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.plan}><td>{row.plan}</td><td>{row.max_percent == null ? '—' : `${row.max_percent}%`}</td><td>{row.busy_minutes}분</td>
      <td>{row.imbalance}%p</td><td>{number(row.max_overflow)}대</td><td>{number(row.max_backlog)}대</td>
      <td>{number(row.staff_shortfall)}명·구간</td><td>{number(row.staff_hours)}시간</td><td>{number(row.moved)}대</td></tr>)}</tbody></table></div>
}

// ----- 운영 현황 -----
function Overview({ status, day, navigate }) {
  const thresholds = status.thresholds
  const forecast = useRequest('/api/forecast?' + params({ day, interval: '60' }))
  const live = useLive()
  const plan = useRequest('/api/recommendation?' + params({ day }))
  const data = forecast.data
  const worst = data?.by_gate.filter(row => status.main_gates.includes(row.gate)).sort((a, b) => b.peak_percent - a.peak_percent)[0]
  const slot = worst ? Math.min(95, Math.floor((Number(worst.peak_time.slice(11, 13)) * 60 + Number(worst.peak_time.slice(14, 16))) / 15)) : 72
  const why = useRequest(worst ? '/api/explain?' + params({ day, gate: worst.gate, slot, target: 'remaining' }) : null)
  return <>
    {forecast.error && <Notice danger>{forecast.error}</Notice>}
    {data && <>
      {data.retrospective && <Notice>{day}의 하루 전 발행 예측을 재현합니다. 관측값은 보고서와 모델 평가에서 비교할 수 있습니다.</Notice>}
      <div className="stats">
        <Stat icon={Radio} label="실시간 합계 (동2·남2·북2)" value={live?.total} tone="green"
          detail={live?.available ? `${time(live.fetched_at)} 기준 · 출차 기록 없는 장기주차 포함 가능` : '수신 대기'} />
        <Stat icon={ArrowDownRight} label="예상 입차" value={data.summary.entry_total} detail={`입차 집중 ${time(data.summary.peak_entry_time)} · 15분 최대 ${number(data.summary.peak_entries)}대`} />
        <Stat icon={ArrowUpRight} label="예상 출차" value={data.summary.exit_total} tone="violet" detail={`출차 집중 ${time(data.summary.peak_exit_time)} · 15분 최대 ${number(data.summary.peak_exits)}대`} />
        <Stat icon={Gauge} label="최대 점유율" value={worst ? `${Math.round(worst.peak_percent)}` : null} unit="%" tone="amber"
          detail={worst ? `${worst.gate} ${time(worst.peak_time)} · ${worst.full_at ? `만차 예상 ${time(worst.full_at)}` : worst.busy_windows.length ? `혼잡 ${windowText(worst.busy_windows)}` : '혼잡 기준 미만'}` : '—'} />
      </div>
      {day === status.today && <ShortTerm live={live} thresholds={thresholds} />}
      <div className="split">
        <Card title="출입구별 혼잡 전망" detail={`15분 재차량 추정 · 혼잡 ${thresholds.busy}% · 만차 ${thresholds.full}%`}
          action={<button className="text-button" onClick={() => navigate('forecast')}>상세 예측 <ChevronRight size={15} /></button>}>
          <GateOutlook data={{ ...data, by_gate: data.by_gate.filter(row => status.main_gates.includes(row.gate)) }} thresholds={thresholds} />
          <div className="card-footnote">점유율은 예상 잔류 차량을 추정 수용 대수로 나눈 값입니다. 기준은 2025년 출입구별 일 최대 재차량의 99 백분위입니다 ({status.main_gates.map(gate => `${gate} ${number(status.capacity[gate])}대`).join(' · ')}).</div>
        </Card>
        <Card title="오늘의 공연 일정" detail={data.holiday ? `공휴일 · ${data.holiday}` : ['토', '일'].includes(weekdayName(day)) ? '주말' : '평일'}>
          <EventList events={data.events} />
        </Card>
      </div>
      <div className="split">
        <Card title="추천 운영 방안" detail={plan.data ? `가장 붐비는 4시간 ${time(plan.data.start)}~${time(plan.data.end)} · 기본 가정으로 OR-Tools 최적화` : '최적화 계산 중…'}
          action={<button className="text-button" onClick={() => navigate('operations')}>조건 바꿔 비교 <ChevronRight size={15} /></button>}>
          {plan.error && <Notice danger>{plan.error}</Notice>}
          {plan.data && <>
            <ShiftTable shifts={plan.data.shifts} crews={plan.data.crews} />
            <div className="card-footnote">{plan.data.moves.length
              ? plan.data.moves.map(move => `${move.from} → ${move.to} ${number(move.vehicles)}대 유도`).join(' · ')
              : '목표 점유율을 넘지 않아 차량 분산이 필요하지 않습니다.'}
              {' '}· 최대 점유율 {plan.data.comparison[0].max_percent}% → {plan.data.comparison.at(-1).max_percent}%</div>
          </>}
        </Card>
        <Card title="주요 혼잡 영향 요인" detail={worst ? `${worst.gate} ${time(worst.peak_time)} 잔류 차량 예측의 SHAP 기여도` : ''}
          action={<button className="text-button" onClick={() => navigate('factors')}>요인 분석 <ChevronRight size={15} /></button>}>
          {why.data && <Bars rows={why.data.factors.slice(0, 5).map(item => ({ label: item.label, value: item.percent ?? item.value, signed: true }))}
            unit={why.data.factors[0]?.percent != null ? '%p' : '대'} />}
          {why.data && <div className="card-footnote">기준 예측 {number(Math.round(why.data.base))}대 → 최종 {number(why.data.prediction)}대 · {why.data.model}. SHAP은 예측에 기여한 정도이며 인과관계를 뜻하지 않습니다.</div>}
        </Card>
      </div>
      {data.occupancy.length > 0 && <Card title="시간대별 점유율 예측" detail="1시간 구간의 최대 점유율 (08~23시)">
        <OccupancyTable rows={data.occupancy.filter(row => Number(row.time.slice(11, 13)) >= 8)} gates={status.main_gates} thresholds={thresholds} />
      </Card>}
    </>}
    {forecast.loading && !data && <p className="empty" role="status">예측을 불러오는 중…</p>}
  </>
}

function ShortTerm({ live, thresholds }) {
  const nowcast = live?.nowcast
  const aggregate = live?.aggregate_forecast
  return <>
    <Card title="동2·남2·북2문 실시간 단기 예측" detail="공식 사이트와 같은 세 출입구 합계 · 기준 2,200대">
      {aggregate ? <>
        <div className="table-scroll"><table><thead><tr><th>예측 구간</th><th>대상 시각</th><th>예상 주차대수</th><th>예상 점유율</th></tr></thead>
          <tbody>{aggregate.rows.map(row => <tr key={row.at}><td>{row.horizon_minutes}분 후</td><td>{dateAndTime(row.at)}</td>
            <td>{number(row.total)}대</td><td><Chip percent={row.percent} thresholds={thresholds} /></td></tr>)}</tbody></table></div>
        <div className="card-footnote">{time(aggregate.anchor)} 예측 기준 · 마지막으로 확인한 공식 합계 {number(aggregate.starting_total)}대 · {aggregate.rows[0].model}</div>
      </> : <Notice>단기 예측을 만들기 위해 최근 공식 합계를 기다리고 있습니다.</Notice>}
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
      <div className="card-footnote">{time(nowcast.observed_at)} 공식 합계 {number(nowcast.observed)}대 · 15분 전 {number(nowcast.recent['15'])} · 1시간 전 {number(nowcast.recent['60'])}</div>
    </> : <Notice>최근 10분 안에 수집된 실시간 합계가 필요합니다.</Notice>}
    {live?.gate_estimates?.length > 0 && <div className="table-scroll"><table><thead><tr><th>출입구</th><th>현재 잔류 추정</th><th>점유율 추정</th></tr></thead>
      <tbody>{live.gate_estimates.map(row => <tr key={row.gate}><td>{row.gate}</td><td>{number(row.remaining)}대</td>
        <td><Chip percent={row.percent} thresholds={thresholds} /></td></tr>)}</tbody></table></div>}
    </Card>
  </>
}

function useLive() {
  const [live, setLive] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => request('/api/live', controller.signal).then(setLive).catch(() => {})
    refresh()
    const timer = setInterval(refresh, 60_000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [])
  return live
}

// ----- AI 예측 -----
function ForecastPanel({ status, settings, change }) {
  const [field, setField] = useState('remaining')
  const state = useRequest('/api/forecast?' + params({ day: settings.date, days: settings.days, interval: settings.interval, gate: settings.gate, method: settings.method }))
  const outlook = useRequest('/api/outlook?' + params({ start: status.today, days: 14 }))
  const data = state.data
  const target = field === 'percent' ? 'remaining' : field
  const chooseDay = (date, days = 1) => change({ date, days })
  const upcoming = new Date(status.today + 'T00:00:00Z').getUTCDay()
  const thresholds = status.thresholds
  return <>
    <div className="filters">
      <Input label="기준 날짜"><input type="date" value={settings.date} onChange={e => e.target.value && chooseDay(e.target.value, settings.days)} /></Input>
      <Input label="조회 기간"><select value={settings.days} onChange={e => change({ days: Number(e.target.value) })}>
        <option value="1">하루</option><option value="2">이틀</option><option value="7">일주일</option></select></Input>
      <Input label="시간 단위"><select value={settings.interval} onChange={e => change({ interval: e.target.value })}>
        <option value="15">15분</option><option value="30">30분</option><option value="60">1시간</option></select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={settings.gate} set={gate => change({ gate })} /></Input>
      <Input label="예측 방식"><select value={settings.method} onChange={e => change({ method: e.target.value })}>
        {Object.entries(METHODS).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Input>
      <div className="quick" aria-label="날짜 바로가기">
        <button onClick={() => chooseDay(status.today)}>오늘</button><button onClick={() => chooseDay(addDay(status.today, 1))}>내일</button>
        <button onClick={() => chooseDay(addDay(status.today, upcoming === 0 ? -1 : 6 - upcoming), 2)}>이번 주말</button>
        <button onClick={() => chooseDay(addDay(status.today, (8 - upcoming) % 7 || 7), 7)}>다음 주</button>
      </div>
    </div>
    {state.error && <Notice danger>{state.error}</Notice>}
    {state.loading && !data && <p className="fetching" role="status">예측을 불러오는 중…</p>}
    {data && <div className={state.loading ? 'updating stack' : 'stack'} aria-busy={state.loading}>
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
      <div className="split">
        {data.occupancy.length > 0 && <Card title="시간대별 주차장 점유율" detail={data.days > 1 ? '첫날 08~23시 · 1시간 최대값' : '08~23시 · 1시간 최대값'}>
          <OccupancyTable rows={data.occupancy.filter(row => row.time.slice(0, 10) === data.date && Number(row.time.slice(11, 13)) >= 8)} gates={status.main_gates} thresholds={thresholds} />
        </Card>}
        <Card title="공연 일정" detail="공식 캘린더 회차와 2025년 관람객 실적 기반 추정"><EventList events={data.events} /></Card>
      </div>
    </div>}
    <Card title="날짜별 혼잡도 비교" detail="오늘부터 14일 · 출입구별 예상 최대 점유율">
      {outlook.error && <Notice danger>{outlook.error}</Notice>}
      {outlook.data && <div className="table-scroll"><table><thead><tr><th>날짜</th><th>등급</th>{status.main_gates.map(gate => <th key={gate}>{gate}</th>)}<th>예상 입차</th><th>공연</th></tr></thead>
        <tbody>{outlook.data.days.map(row => <tr key={row.date}>
          <td><button className="table-link" onClick={() => chooseDay(row.date)}>{row.date.slice(5)} ({weekdayName(row.date)}){row.holiday ? ' · 휴일' : ''}</button></td>
          <td><span className={`chip ${row.level === '만차' ? 'full' : row.level === '혼잡' ? 'busy' : 'ok'}`}>{row.level}</span></td>
          {row.gates.map(item => <td key={item.gate}><Chip percent={item.peak_percent} thresholds={thresholds} /> <small className="muted">{time(item.peak_time)}</small></td>)}
          <td>{number(row.entries)}대</td><td className="wrap">{row.events.length ? [...new Set(row.events.map(event => event.venue))].join(', ') : '—'}</td>
        </tr>)}</tbody></table></div>}
    </Card>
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
  const groups = useRequest(status.demo ? null : '/api/factors')
  const data = prediction.data
  const percent = target === 'remaining' && data?.capacity
  return <>
    <div className="split">
      <Card title="예측값에 기여한 변수" detail={`${day} · TreeSHAP 기여도 (${percent ? '점유율 %p' : '차량 대수'})`}
        action={<div className="inline-controls compact">
          <GateSelect gates={status.gates} value={gate} set={setGate} all={false} /><TimeSelect value={slot} set={setSlot} />
          <select value={target} onChange={e => setTarget(e.target.value)}>{['entries', 'exits', 'remaining'].map(key => <option key={key} value={key}>{LABEL[key]}</option>)}</select>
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
        action={<Switch options={{ entries: '입차', exits: '출차', remaining: '잔류' }} value={globalTarget} set={setGlobalTarget} label="대상" />}>
        {global.data ? <Bars rows={global.data.factors.slice(0, 10)} unit="대" /> : <p className="empty">계산 중…</p>}
      </Card>
    </div>
    {groups.error && <Notice danger>{groups.error}</Notice>}
    {groups.data && <>
      <div className="split even">
        <Card title="공연 개최일과 일반 날짜" detail="2025년 일별 평균 · 출입구 최대 점유율 기준"><GroupChart rows={groups.data.event} /><GroupTable rows={groups.data.event} /></Card>
        <Card title="주말·평일·공휴일 비교" detail="2025년 일별 평균"><GroupChart rows={groups.data.day_type} /><GroupTable rows={groups.data.day_type} /></Card>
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
        <Switch options={{ entries: '입차', exits: '출차', remaining: '잔류' }} value={target} set={setTarget} label="대상" /></div>}>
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

function Backtest({ dates, status }) {
  const [day, setDay] = useState(dates.at(-1))
  const [gate, setGate] = useState('all')
  const [target, setTarget] = useState('remaining')
  const [horizon, setHorizon] = useState('1')
  const trace = useRequest('/api/backtest?' + params({ day, gate, target, horizon }))
  return <Card title="평가일 관측값과 예측 비교" detail="학습에 넣지 않았던 날짜에서 당시 조건으로 만든 예측선을 다시 표시합니다.">
    <div className="inline-controls">
      <Input label="평가일"><select value={day} onChange={e => setDay(e.target.value)}>{dates.map(value => <option key={value} value={value}>{value} ({weekdayName(value)})</option>)}</select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
      <Input label="지표"><select value={target} onChange={e => setTarget(e.target.value)}>{['entries', 'exits', 'remaining'].map(key => <option key={key} value={key}>{LABEL[key]}</option>)}</select></Input>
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
function Operations({ status, day }) {
  const names = status.main_gates
  const [slot, setSlot] = useState(64)
  const [length, setLength] = useState(24)
  const [gatePlans, setGatePlans] = useState(() => names.map(name => ({
    name, capacity: status.capacity[name], minimum_staff: 1, closed_spaces: 0, extra_exit_lanes: 0, starting_vehicles: null, ...status.operations_defaults[name],
  })))
  const [form, setForm] = useState({ staff: 12, target_percent: 85, reroute: true, method: 'optimized', divert_share: 40, shift_hours: 4, vehicles_per_staff: 40, exit_limit_per_staff: '', surge_out: 0, surge_gate: names[0], venue_gate: '' })
  const [chartGate, setChartGate] = useState(names[0])
  const [run, setRun] = useState({})
  const [paused, setPaused] = useState(false)
  const set = (key, value) => setForm(old => ({ ...old, [key]: value }))
  const change = (index, key, value) => setGatePlans(items => items.map((item, i) => i === index ? { ...item, [key]: value } : item))
  const runScenario = async event => {
    event?.preventDefault()
    setPaused(true)
    try {
      const data = await request('/api/simulate?' + params({ day, slot, slots: length }), undefined, {
        ...form, gates: gatePlans, venue_gate: form.venue_gate || null, exit_limit_per_staff: form.exit_limit_per_staff === '' ? null : Number(form.exit_limit_per_staff),
      })
      setRun({ data })
    } catch (error) { setRun({ error: error.message }) } finally { setPaused(false) }
  }
  useEffect(() => { if (names.length) runScenario() }, [])
  return <>
    <Notice>수요는 AI 예측값이고, 인력 배치와 미처리 차량은 시뮬레이션 결과입니다. 처리량 기본값은 2025년 15분 관측 상위 10개 구간 평균입니다. 차로 수와 차로당 처리량을 입력하면 차로 추가 시나리오를 비교할 수 있습니다.</Notice>
    {names.length ? <Card title="운영 조건" detail={`${day} · 15분 단위로 조치 없음, 규칙 기반, 최적화 운영안을 같은 수요에서 비교합니다.`}>
      <form className="scenario-form" onSubmit={runScenario}>
        <div className="form-grid">
          <Input label="의사결정 방식"><select value={form.method} onChange={e => set('method', e.target.value)}>
            <option value="optimized">최적화 (LP·정수계획)</option><option value="rule">규칙 기반</option></select></Input>
          <Input label="시작 시간"><TimeSelect value={slot} set={setSlot} /></Input>
          <Input label="운영 기간"><select value={length} onChange={e => setLength(Number(e.target.value))}>
            <option value={8}>2시간</option><option value={16}>4시간</option><option value={24}>6시간</option><option value={32}>8시간</option><option value={48}>12시간</option></select></Input>
          <Input label="가용 인력 (명)"><input type="number" min="0" max="100" value={form.staff} onChange={e => set('staff', Number(e.target.value))} required /></Input>
          <Input label="교대 근무 길이 (시간)"><input type="number" min="1" max="12" value={form.shift_hours} onChange={e => set('shift_hours', Number(e.target.value))} required /></Input>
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
        <div className="form-actions">
          <label className="checkbox"><input type="checkbox" checked={form.reroute} onChange={e => set('reroute', e.target.checked)} />빈 자리가 있는 게이트로 신규 차량 분산</label>
          <button className="primary" disabled={paused} type="submit"><SlidersHorizontal size={16} />{paused ? '계산 중…' : '운영안 비교'}</button>
        </div>
      </form>
    </Card> : <Notice>주요 출입구 이력이 아직 없습니다.</Notice>}
    {run.error && <Notice danger>{run.error}</Notice>}
    {run.data && <>
      <Card title="운영안별 예상 결과" detail={`${dateAndTime(run.data.start)}–${time(run.data.end)} · 최적화 ${run.data.method === 'optimized' ? `완료${run.data.solver ? ` (${run.data.solver === 'optimal' ? '최적해' : '가능해'})` : ''}` : '미사용'}${run.data.peak_bound != null ? ` · 분산 후 이론상 최대 점유율 ${run.data.peak_bound}%` : ''}`}>
        <Comparison rows={run.data.comparison} />
        <div className="card-footnote">혼잡 지속은 어느 출입구든 목표 점유율 이상인 시간, 불균형은 출입구 간 점유율 차이의 평균, 인력 부족은 필요 인원보다 모자란 인원×15분 구간의 합, 투입 인시는 배치 인원×근무 시간의 합입니다. 규칙 기반은 가용 인력 전원이 전 시간 근무하며 15분마다 재배치한다고 가정하고, 최적화는 교대 길이와 1시간 단위 재배치를 지킵니다.</div>
      </Card>
      <div className="split">
        <Card title="추천 인력 배치" detail={`${form.method === 'optimized' ? `${form.shift_hours}시간 교대 · 1시간 단위 게이트 배치 · 정수계획` : '15분마다 업무량 비례 배분'} · 인당 15분 ${form.vehicles_per_staff}대 기준`}><ShiftTable shifts={run.data.shifts} crews={run.data.crews} /></Card>
        <Card title="차량 분산 추천" detail={`목표 ${form.target_percent}% · 응답률 ${form.divert_share}% 이내`}>
          <div className="context-list">{run.data.moves.length ? run.data.moves.map(move => <div key={move.from + move.to}><ArrowRight size={17} /><span>
            <strong>{move.from} → {move.to} {number(move.vehicles)}대</strong><small>{move.from} 방향 신규 유입 차량을 안내 표지·현장 유도로 이동</small></span></div>)
            : <div><Sparkles size={17} /><span><strong>분산이 필요하지 않습니다</strong><small>모든 출입구가 목표 점유율 이하로 예상됩니다.</small></span></div>}</div>
          <div className="table-scroll"><table><thead><tr><th>출입구</th><th>분산 전 최대</th><th>분산 후 최대</th><th>혼잡 구간</th><th>만차 구간</th></tr></thead>
            <tbody>{run.data.gates.map(row => <tr key={row.gate}><td>{row.gate}</td><td><Chip percent={row.baseline_peak} /></td><td><Chip percent={row.scenario_peak} /></td>
              <td>{windowText(row.busy_windows)}</td><td>{windowText(row.full_windows)}</td></tr>)}</tbody></table></div>
        </Card>
      </div>
      <Card title="잔류 차량 변화" detail="조치 없음과 선택 운영안" action={<GateSelect gates={names} value={chartGate} set={setChartGate} all={false} />}>
        <Trend rows={run.data.rows.filter(row => row.gate === chartGate)} dual height={240} />
        <div className="chart-footer"><span className="legend"><i />선택 운영안</span><span className="legend muted"><i />조치 없음</span></div>
        <details className="staff-details"><summary>15분별 배치·처리 상세</summary><div className="table-scroll"><table>
          <thead><tr><th>시각</th><th>출입구</th><th>필요 인력</th><th>배치 인력</th><th>예측 입차</th><th>배정 입차</th><th>잔류 차량</th><th>점유율</th><th>미처리 출차</th></tr></thead>
          <tbody>{run.data.rows.map(row => <tr key={row.time + row.gate}><td>{dateAndTime(row.time)}</td><td>{row.gate}</td><td>{row.need}명</td><td>{row.staff}명</td>
            <td>{number(row.arrivals)}</td><td>{number(row.assigned)}</td><td>{number(row.scenario)}대</td><td>{row.scenario_percent ?? '—'}%</td><td>{number(row.exit_backlog)}대</td></tr>)}</tbody>
        </table></div></details>
      </Card>
    </>}
    <Departure status={status} day={day} />
  </>
}

function Departure({ status, day }) {
  const [mode, setMode] = useState('auto')
  const [departAt, setDepartAt] = useState(84)
  const [gate, setGate] = useState('all')
  const tail = useRequest('/api/departure?' + params(mode === 'auto' ? { day, gate } : { day, gate, slot: departAt }))
  const data = tail.data
  return <Card title="공연 종료 후 출차 혼잡 예측" detail={`출차 시작부터 4시간 · 2025년 대형 공연은 시작 ${status.exit_offset_minutes}분 뒤 출차가 가장 많았습니다.`}>
    <div className="inline-controls">
      <Input label="기준 시각"><select value={mode} onChange={e => setMode(e.target.value)}><option value="auto">마지막 대형 공연 기준 자동</option><option value="manual">직접 선택</option></select></Input>
      {mode === 'manual' && <Input label="출차 시작"><TimeSelect value={departAt} set={setDepartAt} /></Input>}
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
    </div>
    {tail.error && <Notice danger>{tail.error}</Notice>}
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
  </Card>
}

// ----- 보고서 -----
function ParkingBenchmark() {
  const { data, error } = useRequest('/api/parking-benchmark')
  const vehicles = value => value == null ? '—' : number(value) + '대'
  const offline = data?.offline_evaluation
  return <Card title="공식 사이트 동시 예측 비교" detail="같은 대상 시각의 예측을 미리 저장하고, 대상 시각 전후 2분의 공식 실측과 비교합니다."
    action={data && <a className="text-button" href={data.source} target="_blank" rel="noreferrer">공식 사이트 <ChevronRight size={15} /></a>}>
    {error && <Notice danger>{error}</Notice>}
    {data && <>
      {data.collecting
        ? <div className="card-footnote">최근 {data.lookback_days}일 동시 예측 {number(data.captured_targets)}개 시각 · 실측 확보 {number(data.observed_targets)}개 시각</div>
        : <Notice>비교를 저장하려면 단기 예측 모델과 PostgreSQL이 필요합니다.</Notice>}
      <div className="table-scroll"><table><thead><tr><th>예측 앞 시간</th><th>비교 표본</th><th>우리 MAE</th><th>공식 MAE</th><th>직전 실측 유지 MAE</th></tr></thead>
        <tbody>{data.scores.map(row => <tr key={row.horizon_minutes}><td>{row.horizon_minutes}분 (±8분)</td><td>{number(row.samples)}건</td>
          <td>{vehicles(row.our_total)}</td><td>{vehicles(row.official_total)}</td><td>{vehicles(row.persistence)}</td></tr>)}</tbody></table></div>
      {data.rows.length > 0 && <div className="table-scroll"><table><thead><tr><th>대상 시각</th><th>수집 시각</th><th>우리 예측</th><th>공식 예측</th><th>공식 실측</th></tr></thead>
        <tbody>{data.rows.map(row => <tr key={row.target_at}><td>{dateAndTime(row.target_at)}</td><td>{dateAndTime(row.captured_at)}</td>
          <td>{vehicles(row.our_total)}</td><td>{number(row.official_percent)}% (약 {vehicles(row.official_total)})</td>
          <td>{row.observed == null ? '미확인' : vehicles(row.observed)}</td></tr>)}</tbody></table></div>}
      <div className="card-footnote">공식 예상 대수는 사이트가 표시한 점유율을 기준 주차대수로 환산합니다. 대상 시각마다 각 예측 구간에 가장 가까운 수집 건을 비교합니다.</div>
      {offline && <details className="card-footnote">
        <summary>공개 실측 로그의 별도 테스트 점수</summary>
        <p>관측 {number(offline.raw_observations)}건 · 학습 {offline.partition.train.count}일 · 검증 {offline.partition.validation.count}일 · 테스트 {offline.partition.test.count}일 ({offline.partition.test.start}~{offline.partition.test.end})</p>
        <div className="table-scroll"><table><thead><tr><th>예측 앞 시간</th><th>테스트 표본</th><th>우리 MAE</th><th>직전 실측 유지 MAE</th></tr></thead>
          <tbody>{Object.entries(offline.horizons).map(([minutes, row]) => <tr key={minutes}><td>{minutes}분</td>
            <td>{number(row.test[row.selected].samples)}건</td><td>{vehicles(row.test[row.selected].mae)}</td><td>{vehicles(row.test.persistence.mae)}</td></tr>)}</tbody></table></div>
      </details>}
    </>}
  </Card>
}

function Reports({ status, day }) {
  const [mode, setMode] = useState(status.demo ? 'forecast' : 'actual')
  const [kind, setKind] = useState('weekly')
  const [start, setStart] = useState(status.final_training_start || day)
  const [gate, setGate] = useState('all')
  const spec = { daily: [1, 'daily'], weekly: [7, 'daily'], month: [31, 'daily'], monthly: [365, 'monthly'] }[kind]
  const query = '/api/history?' + params({ start: kind === 'monthly' ? (status.final_training_start || start) : start, days: mode === 'forecast' ? Math.min(spec[0], 31) : spec[0], gate, mode, period: mode === 'forecast' ? 'daily' : spec[1] })
  const state = useRequest(query)
  const factors = useRequest(status.demo ? null : '/api/factors')
  const outlook = useRequest('/api/outlook?' + params({ start: status.today, days: 14 }))
  const operation = useRequest('/api/recommendation?' + params({ day }))
  const data = state.data
  return <>
    <ParkingBenchmark />
    <div className="filters">
      <Input label="유형"><select value={mode} onChange={e => { setMode(e.target.value); setStart(e.target.value === 'forecast' ? day : status.final_training_start || day) }}>
        <option value="actual" disabled={status.demo}>관측 보고서</option><option value="forecast">예측 보고서</option></select></Input>
      <Input label="기간"><select value={kind} onChange={e => setKind(e.target.value)}>
        <option value="daily">일간</option><option value="weekly">주간</option><option value="month">31일</option>
        {mode === 'actual' && <option value="monthly">월간 (연간 월별)</option>}</select></Input>
      {kind !== 'monthly' && <Input label="시작 날짜"><input type="date" value={start} onChange={e => e.target.value && setStart(e.target.value)} /></Input>}
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
    </div>
    <Card title={kind === 'monthly' ? '월간 주차 현황' : '일별 주차 현황'} detail={data ? `${data.available_days}일 집계 · 점유율은 기준 수용 대수 대비` : ''}
      action={data && !state.loading && <a className="primary" href={query + '&download=true'}><ArrowDownToLine size={16} />CSV 저장</a>}>
      {state.error && <Notice danger>{state.error}</Notice>}
      {state.loading && <p className="empty" role="status">보고서를 불러오는 중…</p>}
      {data && (data.period === 'monthly'
        ? <div className="table-scroll"><table><thead><tr><th>월</th><th>집계일</th><th>입차</th><th>출차</th><th>최대 잔류</th><th>최대 시각</th><th>혼잡일</th></tr></thead>
          <tbody>{data.rows.map(row => <tr key={row.date}><td>{row.date}</td><td>{row.days}일</td><td>{number(row.entry_total)}</td><td>{number(row.exit_total)}</td>
            <td>{number(row.peak_remaining)}</td><td>{dateAndTime(row.peak_time)}</td><td>{row.busy_days}일</td></tr>)}</tbody></table></div>
        : <div className="table-scroll"><table><thead><tr><th>날짜</th><th>입차</th><th>출차</th><th>최대 잔류</th><th>최대 점유율</th><th>잔류 피크</th><th>만차</th></tr></thead>
          <tbody>{data.rows.map(row => <tr key={row.date}><td>{row.date} ({weekdayName(row.date)})</td><td>{number(row.entry_total)}</td><td>{number(row.exit_total)}</td>
            <td>{number(row.peak_remaining)}</td><td>{row.peak_percent != null ? <Chip percent={row.peak_percent} thresholds={status.thresholds} /> : '—'}</td>
            <td>{row.peak_time ? time(row.peak_time) : '관측 없음'}</td><td>{row.full_at ? time(row.full_at) : '—'}</td></tr>)}</tbody></table></div>)}
    </Card>
    <div className="split even">
      <Card title="향후 행사 대비 운영 계획" detail="오늘부터 14일 중 혼잡 이상 예상일">
        {outlook.data && <div className="context-list">{outlook.data.days.filter(row => row.level !== '보통').slice(0, 8).map(row => <div key={row.date}><AlertTriangle size={16} /><span>
          <strong>{row.date.slice(5)} ({weekdayName(row.date)}) · {row.level} · {row.worst.gate} 최대 {Math.round(row.worst.peak_percent)}% ({time(row.worst.peak_time)})</strong>
          <small>{row.events.length ? row.events.map(event => `${event.venue} ${time(event.start)}`).join(', ') : '공연 없음'} · 예상 입차 {number(row.entries)}대 · {row.worst.gate} 인력 증원과 인접 게이트 유도 준비</small>
        </span></div>)}{!outlook.data.days.some(row => row.level !== '보통') && <div><Sparkles size={16} /><span><strong>혼잡 기준을 넘는 날이 예상되지 않습니다.</strong></span></div>}</div>}
      </Card>
      <Card title="주요 혼잡 발생일 (2025)" detail="출입구 최대 점유율 상위 10일">
        {factors.data && <div className="table-scroll"><table><thead><tr><th>날짜</th><th>출입구</th><th>최대 점유율</th><th>입차</th><th>공연 관람객</th><th>동시 공연</th></tr></thead>
          <tbody>{factors.data.top_days.map(row => <tr key={row.date}><td>{row.date} ({weekdayName(row.date)})</td><td>{row.gate || '—'}</td><td><Chip percent={row.peak_percent} thresholds={status.thresholds} /></td>
            <td>{number(row.entries)}대</td><td>{row.audience == null ? '자료 없음' : `${number(row.audience)}명`}</td><td>{row.shows}개</td></tr>)}</tbody></table></div>}
      </Card>
    </div>
    {operation.data && <Card title="행사 대비 운영안 비교" detail={`${day} ${time(operation.data.start)}~${time(operation.data.end)} · 예측된 수요로 시뮬레이션`}>
      <Comparison rows={operation.data.comparison} />
    </Card>}
    <PublicEvidence />
  </>
}

function PublicEvidence() {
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
      action={<a className="text-button" href={data.facility_source} target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="table-scroll"><table><thead><tr><th>주차구역</th><th>인근 시설</th><th>안내 대수</th><th>대표 출입구</th></tr></thead>
        <tbody>{data.facilities.map(row => <tr key={row.zone}><td>{row.zone}</td><td>{row.venue}</td>
          <td>{number(row.capacity)}대</td><td>{row.gate}</td></tr>)}</tbody></table></div>
    </Card>}
    {data.rental.length > 0 && <Card title="2025년 공연장별 대관 인원" detail="대관 CSV의 신청·정산 인원 중앙값입니다. 집계에는 값이 있는 기록만 들어갑니다.">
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
  const qualityBasis = market ? `월별 CSV ${status.quality.market_days}일 · 일괄 표본 ${status.quality.sample_days.length}일 보완` :
    status.quality ? `API 보고 ${number(status.quality.reported_total)}건` : ''
  const sources = [
    [market ? '올림픽공원 차량 이용현황 월별 CSV' : '올림픽공원 2025 입출차정보 (15159093)', status.demo ? '원본 대기' : `${number(history.year_rows ?? history.raw_rows)}행 · ${history.start} ~ ${history.end}`, '출입구별 15분 입차·출차·잔류 차량과 관측 처리량'],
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
      <Stat icon={Database} label="입출차 기록 (수신)" value={history.year_rows ?? history.raw_rows} unit="행" detail={qualityBasis || (history.start ? `${history.start} ~ ${history.end}` : '시연 프로필')} />
      <Stat icon={CalendarDays} label="학습 날짜" value={status.final_training_days} unit="일" tone="green" detail={history.full_year ? `${history.year}년 전체` : `연간 ${history.calendar_days}일 중 사용한 관측일`} />
      <Stat icon={GitFork} label="입출구 상이 차량" value={history.different_gates} unit="건" tone="violet" detail="입구와 출구가 다른 기록" />
      <Stat icon={Users} label="평가 기간" value={status.validation_dates.length} unit="일" tone="amber" detail={`${status.validation_dates[0]} ~ ${status.validation_dates.at(-1)}`} />
    </div>
    <Card title="사용한 공개데이터" detail={`공개자료와 현재 불러온 범위 · 저장소 ${status.database ?? '파일'}`}>
      <div className="table-scroll"><table><thead><tr><th>데이터</th><th>현재 상태</th><th>활용</th></tr></thead>
        <tbody>{sources.map(row => <tr key={row[0]}>{row.map(value => <td key={value} className="wrap">{value}</td>)}</tr>)}</tbody></table></div>
    </Card>
    <div className="split even">
      {!status.demo && <Card title={`${history.year}년 학습 범위`} detail={market ? qualityBasis : status.quality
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
      </Card>}
      <Card title={market ? '출입구별 15분 출차량' : '출구 차로별 15분 처리량'} detail="2025년 관측 · 상위 10개 구간 평균을 시뮬레이션 처리량 기본값으로 사용">
        <div className="table-scroll"><table><thead><tr><th>출입구</th>{!market && <th>차로</th>}<th>95%</th><th>99%</th><th>상위 10개 평균</th></tr></thead>
          <tbody>{status.main_gates.flatMap(gate => (market ? [throughput[gate]].filter(Boolean) : lanes[gate] || []).map(lane => <tr key={gate + (lane.lane || '')}><td>{gate}</td>{!market && <td>{lane.lane}</td>}
            <td>{lane.p95}대</td><td>{lane.p99}대</td><td>{lane.peak}대</td></tr>))}</tbody></table></div>
      </Card>
    </div>
    <Card title="공연 변수 구성" detail={events.calibration.matched_show_days
      ? `연계 데이터 공연 표시는 회차 시작 ${-events.calibration.offset_hours}시간 전부터 ${events.calibration.block_hours}시간 (캘린더 ${events.calibration.matched_show_days}개 회차로 확인)`
      : '공식 공연 일정에서 회차 시각을 사용합니다. 관람객 추정에는 공연 연계 파일이 필요합니다.'}>
      <div className="table-scroll"><table><thead><tr><th>공연장</th><th>인근 출입구</th><th>2025 공연당 관람객 중앙값</th></tr></thead>
        <tbody>{Object.entries(events.venue_audience).map(([venue, value]) => <tr key={venue}><td>{venue}</td>
          <td>{({ 'KSPO DOME': '북2문', '티켓링크 라이브 아레나': '동2문', '올림픽홀': '동2문', '우리금융아트홀': '남2문', '88잔디마당': '남2문' })[venue] || '—'}</td><td>{number(value)}명</td></tr>)}</tbody></table></div>
      <div className="card-footnote">모델 입력 {status.features.length}개: {[...new Set(status.features.map(item => item.group))].join(' · ')}</div>
    </Card>
  </>
}

function App() {
  const [view, setView] = useState(() => Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
  const [settings, setSettings] = useState({ date: isoDay(), days: 1, interval: '30', gate: 'all', method: 'recommended' })
  const status = useRequest('/api/status')
  useEffect(() => {
    const update = () => setView(Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const navigate = next => { location.hash = next; setView(next); window.scrollTo(0, 0) }
  const change = updates => setSettings(old => ({ ...old, ...updates }))
  const dated = ['overview', 'factors', 'operations'].includes(view)
  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href="#overview"><span className="brand-icon"><ParkingSquare size={26} strokeWidth={1.9} /></span>
        <span>올림픽공원 <small>주차 운영 의사결정</small></span></a>
      <nav aria-label="주차 운영 메뉴">
        {NAV.map(([id, label, Icon]) => <a href={`#${id}`} key={id} onClick={() => navigate(id)} aria-current={view === id ? 'page' : undefined}>
          <Icon size={18} strokeWidth={1.9} />{label}</a>)}
      </nav>
      <div className="side-foot"><span className="signal" /><span>사내 운영 지원<small>KST · 서울 송파구</small></span></div>
    </aside>
    <div className="body">
      <header className="topbar"><div><span>올림픽공원</span><ChevronRight size={14} /><strong>{TITLES[view]}</strong></div>
        {status.data && <span className={`status-pill ${status.data.demo ? 'demo' : ''}`}><span />{status.data.demo ? '시연 데이터' : `${status.data.history.year}년 입출차 ${number(status.data.history.year_rows)}건 학습`}</span>}</header>
      <main>
        <header className="page-title"><div><h1>{TITLES[view]}</h1><p>{SUBTITLES[view]}</p></div>
          <div className="page-date"><CalendarDays size={17} />{dated
            ? <input aria-label="작업 기준일" type="date" value={settings.date} onChange={e => e.target.value && change({ date: e.target.value })} />
            : <span>{status.data?.today || settings.date}</span>}</div>
        </header>
        {status.error && <Notice danger>{status.error}</Notice>}
        {status.loading && <p className="empty" role="status">운영 데이터를 불러오는 중…</p>}
        {status.data && <>
          {status.data.demo && <Notice>원본 입출차 파일이 없어 합성 데이터로 동작을 시연하고 있습니다.</Notice>}
          {view === 'overview' && <Overview key={settings.date} status={status.data} day={settings.date} navigate={navigate} />}
          {view === 'forecast' && <ForecastPanel status={status.data} settings={settings} change={change} />}
          {view === 'factors' && <Factors status={status.data} day={settings.date} />}
          {view === 'evaluation' && <Evaluation status={status.data} />}
          {view === 'operations' && <Operations key={settings.date} status={status.data} day={settings.date} />}
          {view === 'reports' && <Reports status={status.data} day={settings.date} />}
          {view === 'data' && <DataStatus status={status.data} />}
        </>}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>)
