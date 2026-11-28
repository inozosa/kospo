import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, ArrowDownToLine, ArrowDownRight, ArrowUpRight, CalendarDays, CarFront,
  ChevronRight, ClipboardList, CloudSun, Database, GitFork, LayoutDashboard, MapPin, ParkingSquare,
  Radio, SlidersHorizontal, Users,
} from 'lucide-react'
import {
  Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import './styles.css'

const NAV = [
  ['overview', '운영 현황', LayoutDashboard], ['forecast', '수요 예측', Activity],
  ['factors', '예측 요인', GitFork], ['operations', '운영 시뮬레이션', SlidersHorizontal],
  ['reports', '보고서', ClipboardList], ['data', '데이터 상태', Database],
]
const TITLES = Object.fromEntries(NAV.map(([key, title]) => [key, title]))
const LABEL = { entries: '예상 입차', exits: '예상 출차', remaining: '예상 잔류 차량' }
const METHODS = { recommended: '평가 결과로 선택', ai: 'AI 모델', previous_day: '전일 기준', previous_week: '전주 기준' }
const number = value => value == null ? '—' : new Intl.NumberFormat('ko-KR').format(value)
const time = value => value?.slice(11, 16) || '—'
const dateAndTime = value => value ? `${value.slice(5, 10).replace('-', '/')} ${time(value)}` : '—'
const isoDay = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
const addDay = (date, offset) => {
  const result = new Date(date + 'T00:00:00Z')
  result.setUTCDate(result.getUTCDate() + offset)
  return result.toISOString().slice(0, 10)
}
const params = values => new URLSearchParams(values).toString()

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

function Trend({ rows, field = 'remaining', interval, dual = false, holdout = false, showAi = true, height = 288, range = 1 }) {
  const labels = { ...LABEL, baseline: '기준 시나리오', scenario: '변경 시나리오',
    actual: '관측값', recommended: '선택 예측', ai: 'AI 예측' }
  const axes = <>
    <CartesianGrid vertical={false} stroke="#e8eef5" strokeDasharray="4 4" />
    <XAxis dataKey="time" tickFormatter={range > 1 ? dateAndTime : time} tickLine={false} axisLine={false}
      tick={{ fontSize: 11, fill: '#64748b' }} minTickGap={range > 1 ? 43 : 27} />
    <YAxis tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: '#64748b' }} width={46} allowDecimals={false} />
    <Tooltip labelFormatter={dateAndTime} formatter={(value, key) => [`${number(value)}대`, labels[key] || key]}
      contentStyle={{ border: '1px solid #dce5f0', borderRadius: 10, boxShadow: '0 8px 32px #10234514' }} />
  </>
  return <div className="chart" style={{ height }} role="img"
    aria-label={holdout ? '평가일 관측값과 선택 예측, AI 예측 비교' : dual ? '기준과 변경 후 예상 잔류 차량 비교' : `${interval || 15}분 단위 ${labels[field]} 그래프`}>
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
        <Area type="linear" dataKey={field} stroke="#1466de" strokeWidth={2.3} fill="url(#areaFill)"
          dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
      </AreaChart>}
    </ResponsiveContainer>
  </div>
}

function Stat({ icon: Icon, label, value, unit = '대', detail, tone = '' }) {
  return <div className="stat card">
    <div className="stat-top"><span>{label}</span><span className={`stat-icon ${tone}`}><Icon size={18} /></span></div>
    <strong>{number(value)} {value != null && <small>{unit}</small>}</strong>
    <p>{detail}</p>
  </div>
}

function GateTable({ data, highlights, setGate }) {
  const rows = [...(data?.by_gate || [])].sort((a, b) => b.entry_total - a.entry_total)
  const primary = rows.filter(row => highlights.includes(row.gate))
  return <div className="table-scroll"><table><thead><tr>
    <th>출입구</th><th>예상 입차</th><th>예상 출차</th><th>잔류 최대 추정</th><th>피크</th>
  </tr></thead><tbody>
    {(primary.length === 0 ? rows : primary).map(row => <tr key={row.gate}>
      <td><button className="table-link" onClick={() => setGate(row.gate)}><MapPin size={14} />{row.gate}</button></td>
      <td>{number(row.entry_total)}대</td><td>{number(row.exit_total)}대</td>
      <td>{number(row.peak_remaining)}대</td><td>{data.days > 1 ? dateAndTime(row.peak_time) : time(row.peak_time)}</td>
    </tr>)}
  </tbody></table></div>
}

function ForecastPanel({ status, settings, change, state, live, overview, navigate }) {
  const [field, setField] = useState('remaining')
  const data = state.data
  const summary = data?.summary
  const [showAll, setShowAll] = useState(false)
  const chooseDay = (date, days = 1) => { change({ date, days }); setShowAll(false) }
  const weekday = new Date(settings.date + 'T00:00:00Z').getUTCDay()
  const upcoming = new Date(status.today + 'T00:00:00Z').getUTCDay()
  const isToday = settings.date === status.today
  return <>
    <div className="filters">
      <Input label="기준 날짜"><input type="date" value={settings.date} onChange={e => e.target.value && chooseDay(e.target.value, settings.days)} /></Input>
      <Input label="조회 기간"><select value={settings.days} onChange={e => change({ days: Number(e.target.value) })}>
        <option value="1">하루</option><option value="2">이틀</option><option value="7">일주일</option>
      </select></Input>
      <Input label="시간 단위"><select value={settings.interval} onChange={e => change({ interval: e.target.value })}>
        <option value="15">15분</option><option value="30">30분</option><option value="60">1시간</option>
      </select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={settings.gate} set={gate => change({ gate })} /></Input>
      <Input label="예측 방식"><select value={settings.method} onChange={e => change({ method: e.target.value })}>
        {Object.entries(METHODS).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select></Input>
      <div className="quick" aria-label="날짜 바로가기">
        <button onClick={() => chooseDay(status.today)}>오늘</button><button onClick={() => chooseDay(addDay(status.today, 1))}>내일</button>
        <button onClick={() => chooseDay(addDay(status.today, upcoming === 0 ? 0 : 6 - upcoming), upcoming === 0 ? 1 : 2)}>주말</button>
        <button onClick={() => chooseDay(addDay(status.today, (8 - upcoming) % 7 || 7), 7)}>다음 주</button>
      </div>
    </div>
    {state.error && <Notice danger>{state.error}</Notice>}
    {state.loading && <p className="fetching" role="status">예측을 불러오는 중…</p>}
    {data && <div className={state.loading ? 'updating' : ''} aria-busy={state.loading}>
      {data.retrospective && <Notice>선택한 날짜의 재현 예측입니다. 실제 관측은 보고서에서 확인할 수 있습니다.</Notice>}
      {overview && <div className="stats">
        <Stat icon={Radio} label="실시간 주차" value={live?.total} tone="green"
          detail={live?.available ? `동2·남2·북2 합계 · ${time(live.fetched_at)}` : '동2·남2·북2 합계 · 수신 대기'} />
        <Stat icon={ArrowDownRight} label="예상 입차" value={summary?.entry_total} detail={`피크 ${data.days > 1 ? dateAndTime(summary?.peak_entry_time) : time(summary?.peak_entry_time)}`} />
        <Stat icon={ArrowUpRight} label="예상 출차" value={summary?.exit_total} tone="violet"
          detail={`피크 ${data.days > 1 ? dateAndTime(summary?.peak_exit_time) : time(summary?.peak_exit_time)}`} />
        <Stat icon={CarFront} label="잔류 차량 피크" value={summary?.peak_remaining} tone="amber"
          detail={`${data.days > 1 ? dateAndTime(summary?.peak_time) : time(summary?.peak_time)} · 입차 게이트 기준`} />
      </div>}
      <Card title="시간대별 주차 수요" detail="입출차량은 구간 합계, 잔류 차량은 구간 마지막 값"
        action={<div className="switch" aria-label="표시 지표">
          {Object.entries(LABEL).map(([key, label]) => <button key={key} aria-pressed={field === key}
            onClick={() => setField(key)}>{label.replace('예상 ', '').replace(' 차량', '')}</button>)}
        </div>}>
        <Trend rows={data.rows} field={field} interval={data.interval} range={data.days} />
        <div className="chart-footer"><span className="legend"><i />{LABEL[field]}</span>
          <span>{data.interval}분 간격 · {data.method === 'recommended' ? status.recommended[field] : data.method === 'ai' ? status.selected[field] : METHODS[data.method]}</span></div>
      </Card>
      <div className="split">
        <Card title="출입구별 예상 수요" detail="잔류 차량은 입차한 게이트를 기준으로 추정합니다."
          action={settings.gate === 'all' && <button className="text-button" onClick={() => setShowAll(!showAll)}>
            {showAll ? '주요 출입구' : '모두 보기'}<ChevronRight size={15} /></button>}>
          <GateTable data={data} highlights={showAll ? status.gates : status.main_gates} setGate={gate => change({ gate })} />
        </Card>
        <Card title="일정 및 날씨" detail={data.holiday ? `공휴일 · ${data.holiday}` : weekday === 0 || weekday === 6 ? '주말' : '평일'}>
          <div className="context-list">
            {data.events.length ? data.events.map(event => <div key={event.name + event.start}><CalendarDays size={17} /><span>
              <strong>{event.name}</strong><small>{event.venue} · {dateAndTime(event.start)}–{time(event.end)}</small>
            </span></div>) : !data.public_events.length && <div><CalendarDays size={17} /><span><strong>조회 기간 내 확인된 공연 없음</strong>
              <small>공식 일정에 게시된 범위에서 표시합니다.</small></span></div>}
            {data.public_events.slice(0, 4).map(event => <div key={event.event_id}><CalendarDays size={17} /><span>
              <strong><a className="source-link" href={event.url} target="_blank" rel="noreferrer">{event.name}</a></strong>
              <small>{event.venue} · {event.first_day.slice(5)}{event.first_day !== event.last_day ? ` ~ ${event.last_day.slice(5)}` : ''}</small>
              {event.time_text && <small>{event.time_text}</small>}
            </span></div>)}
            {data.public_events.length > 4 && <a className="text-button source-link" href="https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoList?mid=a20301010100"
              target="_blank" rel="noreferrer">공식 일정 {data.public_events.length}건 보기 <ChevronRight size={15} /></a>}
            <div><CloudSun size={18} /><span><strong>{data.weather ? `${data.weather.min}–${data.weather.max}℃` : '조회 기간 예보 없음'}</strong>
              <small>{data.weather ? `예보 ${data.weather.hours}시간${status.context.weather_used ? '' : ' · 참고용'}` : '단기예보 제공 기간만 표시합니다.'}</small></span></div>
            {isToday && overview && <button className="text-button" onClick={() => navigate('operations')}>운영안 비교하기 <ChevronRight size={15} /></button>}
          </div>
        </Card>
      </div>
    </div>}
  </>
}

function Factors({ status, day }) {
  const [gate, setGate] = useState(status.main_gates[0] || status.gates[0])
  const [slot, setSlot] = useState(64)
  const [target, setTarget] = useState('remaining')
  const prediction = useRequest('/api/explain?' + params({ day, gate, slot, target }))
  const evalState = useRequest('/api/evaluation')
  const data = prediction.data
  const scores = evalState.data
  const max = Math.max(...(data?.factors || []).map(row => Math.abs(row.value)), 1)
  return <>
    <div className="filters">
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} all={false} /></Input>
      <Input label="시간"><TimeSelect value={slot} set={setSlot} /></Input>
      <Input label="예측값"><select value={target} onChange={e => setTarget(e.target.value)}>
        {Object.entries(LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Input>
    </div>
    {prediction.error && <Notice danger>{prediction.error}</Notice>}
    <Card title="예측값에 기여한 변수" detail={`${day} · SHAP 기여량은 모델이 계산한 값의 설명입니다.`}>
      {data ? <div className="factor-wrap" aria-busy={prediction.loading}>
        <div className="factor-stats"><span>모델 <strong>{data.model}</strong></span>
          <span>기준값 <strong>{number(data.base)}대</strong></span>
          <span>예측값 <strong>{number(data.prediction)}대</strong></span></div>
        {data.factors.filter(factor => factor.value !== 0).map(factor => <div className="factor" key={factor.label}>
          <span>{factor.label}</span><div className="factor-track"><div className={factor.value < 0 ? 'negative' : ''}
            style={{ width: `${Math.abs(factor.value) / max * 100}%` }} /></div>
          <strong>{factor.value >= 0 ? '+' : '−'}{number(Math.abs(factor.value))}대</strong>
        </div>)}
      </div> : <p className="empty">예측 근거를 불러오는 중…</p>}
    </Card>
    <Card title="시계열 검증" detail={scores
      ? `평가 전 학습 ${scores.training_days}일 · 평가 ${scores.days[0]} ~ ${scores.days.at(-1)} · 최종 재학습 ${scores.refit_days}일`
      : '학습 이후 날짜를 따로 평가합니다.'}>
      {evalState.error && <Notice danger>{evalState.error}</Notice>}
      {scores && <>
        <div className="table-scroll"><table><thead><tr><th>비교 모델</th><th>MAE</th><th>RMSE</th><th>R²</th></tr></thead>
          <tbody>{scores.models.map(model => {
            const score = scores.scores[target][model.key]
            return <tr key={model.key}><td>{model.name}{scores.selected[target] === model.key && <span className="table-tag">AI 예측</span>}
              {scores.recommended[target] === model.key && <span className="table-tag best">선택 예측</span>}</td>
              <td>{number(score.mae)}</td><td>{number(score.rmse)}</td><td>{number(score.r2)}</td></tr>
          })}</tbody></table></div>
        <div className="card-footnote">평가 단위는 15분·출입구입니다. 기준일 기록이 비면 학습 데이터의 최근 또는 같은 요일 패턴을 사용합니다.
          {' '}{scores.sarimax.status === 'evaluated'
            ? `SARIMAX 전체 합계 시간별 MAE ${number(scores.sarimax.metrics[target]?.mae)}대`
            : 'SARIMAX 비교에는 연속 학습 데이터 21일 이상이 필요합니다.'}</div>
      </>}
    </Card>
    {scores && <Backtest dates={scores.days} status={status} />}
  </>
}

function Backtest({ dates, status }) {
  const [day, setDay] = useState(dates.at(-1))
  const [gate, setGate] = useState('all')
  const [target, setTarget] = useState('entries')
  const trace = useRequest('/api/backtest?' + params({ day, gate, target }))
  return <Card title="평가일 관측값과 예측 비교"
    detail="학습에 넣지 않았던 날짜에서, 당시 평가에 사용한 예측선을 다시 표시합니다.">
    <div className="inline-controls">
      <Input label="평가일"><select value={day} onChange={e => setDay(e.target.value)}>
        {dates.map(value => <option key={value}>{value}</option>)}</select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
      <Input label="비교할 지표"><select value={target} onChange={e => setTarget(e.target.value)}>
        {Object.entries(LABEL).map(([key, name]) => <option key={key} value={key}>{name.replace('예상 ', '')}</option>)}</select></Input>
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

function Operations({ status, day }) {
  const [slot, setSlot] = useState(60)
  const [length, setLength] = useState(12)
  const [departAt, setDepartAt] = useState(84)
  const [departGate, setDepartGate] = useState('all')
  const names = status.main_gates
  const [gatePlans, setGatePlans] = useState(() => names.map((name, index) => ({
    name, capacity: [850, 650, 650][index], minimum_staff: 1, closed_spaces: 0, extra_exit_lanes: 0, starting_vehicles: null,
  })))
  const [staff, setStaff] = useState(12)
  const [threshold, setThreshold] = useState(85)
  const [reroute, setReroute] = useState(true)
  const [limit, setLimit] = useState('')
  const [lane, setLane] = useState(0)
  const [surge, setSurge] = useState(0)
  const [surgeGate, setSurgeGate] = useState(names[0])
  const [chartGate, setChartGate] = useState(names[0])
  const [run, setRun] = useState({})
  const [paused, setPaused] = useState(false)
  const tail = useRequest('/api/departure?' + params({ day, slot: departAt, gate: departGate }))
  const facilities = useRequest('/api/evidence')
  const change = (index, key, value) => setGatePlans(items => items.map((item, i) => i === index ? { ...item, [key]: value } : item))
  const runScenario = async event => {
    event.preventDefault()
    setPaused(true)
    try {
      const data = await request('/api/simulate?' + params({ day, slot, slots: length }), undefined, {
        gates: gatePlans, staff, target_percent: threshold, reroute, exit_limit_per_staff: limit === '' ? null : Number(limit),
        exit_limit_per_extra_lane: lane, surge_gate: surgeGate, surge_out: surge,
      })
      setRun({ data })
    } catch (error) { setRun({ error: error.message }) }
    finally { setPaused(false) }
  }
  return <>
    <Notice>초기 수용 대수는 시연 가정입니다. 아래 공개 면수를 참고해 조건을 바꾸고 같은 수요에서 운영안을 비교할 수 있습니다.</Notice>
    {names.length ? <Card title="운영 조건" detail={`${day} · 15분 단위로 인력, 차량 유도, 출차 수요를 비교합니다.`}>
      <form className="scenario-form" onSubmit={runScenario}>
        <div className="form-grid">
          <Input label="시작 시간"><TimeSelect value={slot} set={setSlot} /></Input>
          <Input label="운영 기간"><select value={length} onChange={e => setLength(Number(e.target.value))}>
            <option value={4}>1시간</option><option value={12}>3시간</option><option value={24}>6시간</option><option value={32}>8시간</option></select></Input>
          <Input label="가용 인력 (명)"><input type="number" min="0" max="100" value={staff} onChange={e => setStaff(Number(e.target.value))} required /></Input>
          <Input label="분산 목표 점유율 (%)"><input type="number" min="50" max="100" value={threshold} onChange={e => setThreshold(Number(e.target.value))} required /></Input>
        </div>
        <div className="zone-grid">{gatePlans.map((gate, index) => <fieldset key={gate.name}>
          <legend><MapPin size={14} /> {gate.name}</legend>
          {[['capacity', '수용 대수', 10000], ['closed_spaces', '폐쇄 면수', 10000],
            ['minimum_staff', '최소 인력', 50], ['extra_exit_lanes', '추가 출차로', 10]].map(([key, label, max]) =>
            <Input key={key} label={label}><input type="number" min="0" max={max} value={gate[key]}
              onChange={e => change(index, key, Number(e.target.value))} required /></Input>)}
          <Input label="시작 시점 주차 차량"><input type="number" min="0" max="10000" value={gate.starting_vehicles ?? ''}
            placeholder="예측값 사용" onChange={e => change(index, 'starting_vehicles', e.target.value === '' ? null : Number(e.target.value))} /></Input>
        </fieldset>)}</div>
        <div className="form-grid">
          <Input label="인당 15분 처리량"><input type="number" min="1" max="1000" value={limit} placeholder="처리 제한 없음" onChange={e => setLimit(e.target.value)} /></Input>
          <Input label="추가 출차로 15분 처리량"><input type="number" min="0" max="1000" value={lane} onChange={e => setLane(Number(e.target.value))} /></Input>
          <Input label="첫 구간 추가 출차 수요"><input type="number" min="0" max="3000" value={surge} onChange={e => setSurge(Number(e.target.value))} /></Input>
          <Input label="추가 수요 적용 게이트"><GateSelect gates={names} value={surgeGate} set={setSurgeGate} all={false} /></Input>
        </div>
        <div className="form-actions">
          <label className="checkbox"><input type="checkbox" checked={reroute} onChange={e => setReroute(e.target.checked)} />빈 자리가 있는 게이트로 신규 차량 분산</label>
          <button className="primary" disabled={paused} type="submit"><SlidersHorizontal size={16} />{paused ? '비교 중…' : '운영안 비교'}</button>
        </div>
      </form>
    </Card> : <Notice>주요 출입구 이력이 아직 없습니다.</Notice>}
    {facilities.data && <Card title="공식 주차장 면수 참고"
      detail="공식 안내에 수치가 있는 목적지별 주차장입니다. 여러 게이트가 함께 접근하는 구역이 있습니다."
      action={<a className="text-button" href={facilities.data.facility_source} target="_blank" rel="noreferrer">공식 안내 <ChevronRight size={15} /></a>}>
      <details className="staff-details"><summary>공개된 구역과 면수 보기</summary>
        <div className="table-scroll"><table><thead><tr><th>공식 주차 구역</th><th>목적지</th><th>안내 면수</th><th>이용 구역 안내</th></tr></thead>
          <tbody>{facilities.data.facilities.map(row => <tr key={row.zone}><td>{row.zone}</td><td>{row.venue}</td>
            <td>{number(row.capacity)}대</td><td>{row.gate}</td></tr>)}</tbody></table></div>
      </details>
    </Card>}
    {run.error && <Notice danger>{run.error}</Notice>}
    {run.data && <Card title="운영 비교 결과" detail={`${dateAndTime(run.data.start)}–${dateAndTime(run.data.end)} · 초과 차량은 수용 대수를 넘는 예상 수요입니다.`}
      action={<GateSelect gates={names} value={chartGate} set={setChartGate} all={false} />}>
      <Trend rows={run.data.rows.filter(row => row.gate === chartGate)} dual height={240} />
      <div className="chart-footer"><span className="legend"><i />변경 시나리오</span><span className="legend muted"><i />기준 시나리오</span></div>
      <div className="table-scroll"><table><thead><tr><th>출입구</th><th>최대 배치</th><th>기준 피크</th><th>변경 피크</th><th>최대 초과 차량</th><th>미처리 출차</th></tr></thead>
        <tbody>{run.data.gates.map(row => <tr key={row.gate}><td>{row.gate}</td><td>{row.max_staff}명</td>
          <td>{row.baseline_peak == null ? '—' : `${row.baseline_peak}%`}</td>
          <td>{row.scenario_peak == null ? '—' : `${row.scenario_peak}%`}</td>
          <td>{number(row.max_overflow)}대</td><td>{number(row.max_backlog)}대</td></tr>)}</tbody></table></div>
      <div className="card-footnote">{run.data.moves.length ? run.data.moves.map(row => `${row.from} → ${row.to} ${number(row.vehicles)}대`).join(' · ') : '조건에 맞는 차량 분산 이동이 없습니다.'}</div>
      <div className="table-scroll"><table><thead><tr><th>출입구</th><th>혼잡 예상 구간</th><th>만차 예상 구간</th></tr></thead>
        <tbody>{run.data.gates.map(row => <tr key={row.gate}><td>{row.gate}</td>
          {[row.busy_windows, row.full_windows].map((windows, index) => <td key={index}>{windows.length
            ? windows.map(window => `${dateAndTime(window.start)} ~ ${window.end ? dateAndTime(window.end) : '종료 이후'}`).join(' · ')
            : '—'}</td>)}</tr>)}</tbody></table></div>
      <details className="staff-details"><summary>15분별 추천 배치</summary><div className="table-scroll"><table>
        <thead><tr><th>시각</th><th>출입구</th><th>추천 인력</th><th>잔류 차량</th><th>미처리 출차</th></tr></thead>
        <tbody>{run.data.rows.map(row => <tr key={row.time + row.gate}><td>{dateAndTime(row.time)}</td><td>{row.gate}</td>
          <td>{row.staff}명</td><td>{number(row.scenario)}대</td><td>{number(row.exit_backlog)}대</td></tr>)}</tbody>
      </table></div></details>
    </Card>}
    <Card title="공연 종료 후 잔류 추세" detail="선택 시각부터 4시간의 잔류 차량 추정치">
      <div className="inline-controls">
        <Input label="종료 시각"><TimeSelect value={departAt} set={setDepartAt} /></Input>
        <Input label="출입구"><GateSelect gates={status.gates} value={departGate} set={setDepartGate} /></Input>
      </div>
      {tail.error && <Notice danger>{tail.error}</Notice>}
      {tail.data && <>
        <Trend rows={tail.data.rows} height={205} />
        <div className="card-footnote">시작 {number(tail.data.initial)}대 · 시작 수치의 10% 이하 도달 {' '}
          {tail.data.below_ten_percent_at ? dateAndTime(tail.data.below_ten_percent_at) : '조회 범위에서 확인되지 않음'}</div>
      </>}
    </Card>
  </>
}

function Reports({ status, day }) {
  const [mode, setMode] = useState(status.demo ? 'forecast' : 'actual')
  const [start, setStart] = useState(status.observed_dates[0] || day)
  const [days, setDays] = useState(7)
  const [gate, setGate] = useState('all')
  const query = '/api/history?' + params({ start, days, gate, mode })
  const state = useRequest(query)
  const data = state.data
  return <>
    <div className="filters">
      <Input label="유형"><select value={mode} onChange={e => {
        setMode(e.target.value); setStart(e.target.value === 'forecast' ? day : status.observed_dates[0] || day)
      }}><option value="actual" disabled={status.demo}>관측 보고서</option><option value="forecast">예측 보고서</option></select></Input>
      <Input label="시작 날짜"><input type="date" value={start} onChange={e => e.target.value && setStart(e.target.value)} /></Input>
      <Input label="기간"><select value={days} onChange={e => setDays(Number(e.target.value))}>
        <option value={1}>일간</option><option value={7}>주간</option><option value={30}>30일</option>
      </select></Input>
      <Input label="출입구"><GateSelect gates={status.gates} value={gate} set={setGate} /></Input>
    </div>
    <Card title="일별 주차 수요" detail={data ? `${data.available_days}일 조회 가능 · 잔류량은 입차 게이트 기준 추정` : '조회 조건에 해당하는 통계를 표시합니다.'}
      action={data && !state.loading && <a className="primary" href={query + '&download=true'}><ArrowDownToLine size={16} />CSV 저장</a>}>
      {state.error && <Notice danger>{state.error}</Notice>}
      {state.loading && <p className="empty" role="status">보고서를 불러오는 중…</p>}
      {data && <div className="table-scroll"><table><thead><tr><th>날짜</th><th>입차</th><th>출차</th>
        <th>잔류 최대 추정</th><th>잔류 피크 시각</th></tr></thead><tbody>{data.rows.map(row =>
        <tr key={row.date}><td>{row.date}</td><td>{number(row.entry_total)}</td><td>{number(row.exit_total)}</td>
          <td>{number(row.peak_remaining)}</td><td>{row.peak_time ? time(row.peak_time) : '관측 없음'}</td></tr>)}</tbody></table></div>}
    </Card>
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
  const july = data.july
  return <>
    {years.length > 0 && <Card title="공식 월별 주차 통계" detail="올림픽공원만 집계한 월별 공개 통계입니다. 개별 입출차 학습 표본의 건수와 집계 범위가 다릅니다."
      action={<a className="text-button" href="https://www.data.go.kr/data/15131671/fileData.do" target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="chart" style={{height: 218}} role="img" aria-label="연도별 월별 주차 대수 비교">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={trend} margin={{ top: 10, right: 15, bottom: 5, left: 10 }}>
            <CartesianGrid vertical={false} stroke="#e8eef5" strokeDasharray="4 4" />
            <XAxis dataKey="month" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: '#64748b' }} />
            <YAxis tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: '#64748b' }} width={60} tickFormatter={number} />
            <Tooltip formatter={(value, key) => [`${number(value)}대`, `${key}년`]} />
            {years.map((year, index) => <Line key={year} dataKey={String(year)} type="linear" stroke={['#8799af', '#008975', '#1565d8'][index % 3]}
              dot={false} strokeWidth={index === years.length - 1 ? 2.7 : 1.8} isAnimationActive={false} />)}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="chart-footer comparison-legend">{years.map((year, index) => <span className="legend" key={year}>
        <i style={{background: ['#8799af', '#008975', '#1565d8'][index % 3]}} />{year}년 {number(data.monthly.filter(row => row.year === year).reduce((sum, row) => sum + row.vehicles, 0))}대</span>)}</div>
    </Card>}
    {july && <Card title="2024년 7월 입출차 참고" detail={`${number(july.records)}건 · ${july.date_count}일 · 동2·남2·북2를 합친 공개 원본`}
      action={<a className="text-button" href="https://www.data.go.kr/data/15138735/fileData.do" target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="card-footnote">일평균 입차 · 평일 {number(july.weekday_average)}대 · 주말 {number(july.weekend_average)}대</div>
    </Card>}
    {data.congestion_zones.length > 0 && <Card title="주차장별 혼잡 기록" detail="공개 기록에 등급이 등록된 횟수입니다. 시간대별 혼잡 비율을 계산할 때 필요한 전체 관측은 제공되지 않습니다."
      action={<a className="text-button" href="https://www.data.go.kr/data/15164156/fileData.do" target="_blank" rel="noreferrer">출처 <ChevronRight size={15} /></a>}>
      <div className="table-scroll"><table>
        <thead><tr><th>주차장</th><th>원활</th><th>혼잡</th><th>만차</th></tr></thead>
        <tbody>{[...data.congestion_zones].sort((a, b) => b.full - a.full).map(row => <tr key={row.zone}>
          <td>{row.zone}</td><td>{row.clear}건</td><td>{row.busy}건</td><td>{row.full}건</td>
        </tr>)}</tbody>
      </table></div>
    </Card>}
  </>
}

function DataStatus({ status }) {
  const history = status.history
  const sourceRows = [
    ['차량 입출차 이력', status.demo ? '원본 대기' : `${number(history.year_rows ?? history.raw_rows)}행`, '입차·출차 시각 및 게이트, 관측이 검증된 날짜'],
    ['혼잡도 등급 기록', status.congestion ? `${number(status.congestion.records)}행` : '원본 대기', '구역별 원활·혼잡·만차 기록, 관측 시각'],
    ['기상 관측 / 예보', `관측 ${number(status.context.observed_weather_hours)}시간 · 예보 발표 ${status.context.forecast_snapshots}회`, '학습은 관측 기상, 평가와 운영은 발표 시각이 확인된 예보 사용'],
    ['공휴일 / 확정 공연', `공휴일 ${status.context.holidays}일 · 공연 ${status.context.events}건`, '공연명, 장소, 시작·종료, 일정 확정/공개 시각'],
    ['공식 공연 캘린더', `${status.public_events}건`, '예정 일정 안내 · 게시된 날짜 범위와 시간 문구'],
    ['주차·공연·기상 연계 데이터', '학습 미연결', '전체 파일의 시간대 범위와 주차대수 집계 기준을 확인한 뒤 사용'],
    ['스포츠센터 강좌 CSV', '선택 자료', '운영 일정 참고용. 실제 참석 인원과 과거 일정 공개 시각이 있으면 수요 변수로 활용'],
    ['구역별 주차 용량', '운영 입력 필요', '실제 주차구역 ID, 운영가능 면수, 게이트와 주차구역 대응'],
    ['구역별 실시간 주차', '구역 단위 필요', '현황 API는 동2·남2·북2 합계 제공'],
    ['인력과 출차 처리량', '운영 입력 필요', '시간대별 가용 인원, 최소 배치, 차로 처리량과 대기열 실측'],
  ]
  return <>
    <div className="stats">
      <Stat icon={Database} label="입출차 원본" value={history.raw_rows} unit="행" detail={history.start ? `${history.start} ~ ${history.end}` : '시연 프로필'} />
      <Stat icon={CalendarDays} label="최종 학습 날짜" value={status.final_training_days} unit="일" tone="green"
        detail={`${status.final_training_start} ~ ${status.final_training_end}`} />
      <Stat icon={GitFork} label="입출차 게이트 상이" value={history.different_gates} unit="건" tone="violet" detail="입구와 출구가 달랐던 차량 기록" />
      <Stat icon={Users} label="별도 성능 평가" value={status.validation_dates.length} unit="일" tone="amber" detail={status.validation_dates.join(', ')} />
    </div>
    {!status.demo && <Card title={`${history.year}년 학습 범위`}
      detail={history.full_year ? `달력 전체 ${history.calendar_days}일 포함` : `${history.calendar_days}일 중 ${status.final_training_days}일 포함 · ${history.missing_days.length}일 미확인`}>
      <div className="table-scroll"><table><thead><tr><th>월</th><th>입력된 학습일</th></tr></thead>
        <tbody>{Array.from({length: 12}, (_, i) => {
          const month = `${history.year}-${String(i + 1).padStart(2, '0')}`
          return <tr key={month}><td>{month}</td><td>{history.monthly_days[month] || 0}일</td></tr>
        })}</tbody></table></div>
    </Card>}
    <Card title="데이터 원본과 운영 입력" detail="현재 읽은 데이터와 정확한 운영 예측에 필요한 항목입니다.">
      <div className="table-scroll"><table><thead><tr><th>데이터</th><th>현재 상태</th><th>필요한 내용</th></tr></thead>
        <tbody>{sourceRows.map(row => <tr key={row[0]}>{row.map(value => <td key={value}>{value}</td>)}</tr>)}</tbody></table></div>
    </Card>
    <Card title="예측 반영 여부"><div className="card-footnote">
      공연 변수 {status.context.events_used ? '반영' : '학습 자료 대기'} · 날씨 변수 {status.context.weather_used ? '반영' : '학습 자료 대기'}.
      예측 시점에 발표된 예보가 없는 시간은 날씨 값을 비워서 계산합니다.
    </div></Card>
  </>
}

function App() {
  const [view, setView] = useState(() => Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
  const [settings, setSettings] = useState({ date: isoDay(), days: 1, interval: '30', gate: 'all', method: 'recommended' })
  const [live, setLive] = useState(null)
  const status = useRequest('/api/status')
  const forecast = useRequest('/api/forecast?' + params({
    day: settings.date, days: settings.days, interval: settings.interval, gate: settings.gate, method: settings.method,
  }))
  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => request('/api/live', controller.signal).then(setLive).catch(() => {})
    refresh()
    const timer = setInterval(refresh, 60_000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [])
  useEffect(() => {
    const update = () => setView(Object.hasOwn(TITLES, location.hash.slice(1)) ? location.hash.slice(1) : 'overview')
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const navigate = next => { location.hash = next; setView(next); window.scrollTo(0, 0) }
  const change = updates => setSettings(old => ({ ...old, ...updates }))
  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href="#overview"><span className="brand-icon"><ParkingSquare size={26} strokeWidth={1.9} /></span>
        <span>올림픽공원 <small>주차 운영</small></span></a>
      <nav aria-label="주차 운영 메뉴">
        {NAV.map(([id, label, Icon]) => <a href={`#${id}`} key={id} onClick={() => navigate(id)} aria-current={view === id ? 'page' : undefined}>
          <Icon size={18} strokeWidth={1.9} />{label}
        </a>)}
      </nav>
      <div className="side-foot"><span className="signal" /><span>운영 지원 대시보드<small>KST · 서울 송파구</small></span></div>
    </aside>
    <div className="body">
      <header className="topbar"><div><span>올림픽공원</span><ChevronRight size={14} /><strong>{TITLES[view]}</strong></div>
        {status.data && <span className={`status-pill ${status.data.demo ? 'demo' : ''}`}>
          <span />{status.data.demo ? '시연 데이터' : '공개데이터 기반'}
        </span>}</header>
      <main>
        <header className="page-title"><div><h1>{TITLES[view]}</h1>
          <p>{{ overview: '출입구별 수요와 혼잡 시각을 살피고 운영 조건을 비교하세요.',
            forecast: '게이트별 입차, 출차와 예상 잔류 차량을 확인합니다.',
            factors: '시간대별 예측 근거와 모델의 평가 결과를 확인합니다.',
            operations: '인력, 수용 대수와 차량 분산 조건을 바꿔 비교합니다.',
            reports: '관측 및 예측 결과를 기간별 보고서로 확인합니다.',
            data: '학습에 쓴 관측 범위와 추가 운영 데이터를 확인합니다.',
          }[view]}</p></div>
          <div className="page-date"><CalendarDays size={17} />{!['overview', 'forecast', 'reports', 'data'].includes(view)
            ? <input aria-label="작업 기준일" type="date" value={settings.date} onChange={e => e.target.value && change({ date: e.target.value })} />
            : <span>{settings.date}</span>}</div>
        </header>
        {status.error && <Notice danger>{status.error}</Notice>}
        {status.loading && <p className="empty" role="status">운영 데이터를 불러오는 중…</p>}
        {status.data && <>
          {status.data.demo && <Notice>원본 입출차 파일이 없어 합성 데이터로 동작을 시연하고 있습니다.</Notice>}
          {!status.data.demo && !status.data.history.full_year && view === 'overview' && <Notice>
            탐색용 예측 · {status.data.history.year}년 {status.data.history.calendar_days}일 중 {status.data.final_training_days}일로 학습했습니다.
            {' '}모델 성능은 <button className="inline-link" onClick={() => navigate('factors')}>예측 요인</button>에서 확인할 수 있습니다.
          </Notice>}
          {['overview', 'forecast'].includes(view) && <ForecastPanel status={status.data} settings={settings} change={change} state={forecast} live={live} overview={view === 'overview'} navigate={navigate} />}
          {view === 'factors' && <Factors status={status.data} day={settings.date} />}
          {view === 'operations' && <Operations key={settings.date} status={status.data} day={settings.date} />}
          {view === 'reports' && <Reports status={status.data} day={settings.date} />}
          {view === 'data' && <DataStatus status={status.data} />}
        </>}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>)
