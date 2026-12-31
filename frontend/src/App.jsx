import { useEffect, useRef, useState } from 'react'
import RouteMap from './RouteMap.jsx'
import { COLORS, RISK_NAMES, duration, number, time } from './format.js'
import './App.css'

function defaultDeparture() {
  const date = new Date(Date.now() + 60 * 60 * 1000)
  date.setMinutes(0, 0, 0)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

function RiskBadge({ risk }) {
  return (
    <span className="risk-badge" style={{ '--risk': COLORS[risk] }}>
      <span />
      {RISK_NAMES[risk]}
    </span>
  )
}

export default function App() {
  const [form, setForm] = useState({
    origin: 'Chicago, IL, USA',
    destination: 'Nashville, TN, USA',
    departure: defaultDeparture(),
    load_lb: '35000',
    spacing_miles: 25,
  })
  const [plan, setPlan] = useState(null)
  const [selected, setSelected] = useState(1)
  const [checkpoint, setCheckpoint] = useState(null)
  const [mode, setMode] = useState('eta')
  const [hour, setHour] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [fit, setFit] = useState(0)
  const controller = useRef(null)
  const route = plan?.routes.find((item) => item.id === selected)
  const dirty = plan && Object.keys(form).some((key) => form[key] !== plan.input[key])

  useEffect(() => () => controller.current?.abort(), [])

  async function submit(event) {
    event.preventDefault()
    setError('')
    setBusy(true)
    controller.current = new AbortController()
    const timeout = setTimeout(() => controller.current.abort(), 240000)
    try {
      const response = await fetch('/api/plan/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.current.signal,
        body: JSON.stringify({
          ...form,
          departure: new Date(form.departure).toISOString(),
          load_lb: Number(form.load_lb),
        }),
      })
      if (!response.headers.get('content-type')?.includes('application/json'))
        throw new Error(
          'The Django API is not responding. Start the backend on port 8000 and try again.',
        )
      const result = await response.json()
      if (!response.ok)
        throw new Error(result.error || `The request failed (${response.status}). Please retry.`)
      setPlan({ ...result, input: { ...form } })
      setSelected(result.recommended_route_id || result.routes[0].id)
      setCheckpoint(null)
      setMode('eta')
      setHour(0)
    } catch (failure) {
      setError(
        failure.name === 'AbortError'
          ? 'Analysis timed out. Try 50-mile spacing or a shorter trip, then retry.'
          : failure.message === 'Failed to fetch'
            ? 'Cannot reach the API. Check that the backend is running and your connection is available.'
            : failure.message,
      )
    } finally {
      clearTimeout(timeout)
      setBusy(false)
    }
  }

  function update(event) {
    setForm((current) => ({ ...current, [event.target.name]: event.target.value }))
  }

  function selectRoute(id) {
    setSelected(id)
    setCheckpoint(null)
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <h1 className="brand">
          spotter
          <span className="brand-divider" />
          <span className="brand-product">Weather-aware truck routing</span>
        </h1>
      </header>
      <main>
        <div className="workspace">
          <aside className="sidebar">
            <form className="trip-form panel" onSubmit={submit}>
              <div className="section-title">
                <h2>Your trip</h2>
              </div>
              <label>
                <span>Origin</span>
                <input
                  required
                  maxLength={200}
                  name="origin"
                  value={form.origin}
                  onChange={update}
                  placeholder="City, state or latitude, longitude"
                />
              </label>
              <label>
                <span>Destination</span>
                <input
                  required
                  maxLength={200}
                  name="destination"
                  value={form.destination}
                  onChange={update}
                  placeholder="City, state or latitude, longitude"
                />
              </label>
              <label>
                <span>
                  Departure <small>{Intl.DateTimeFormat().resolvedOptions().timeZone}</small>
                </span>
                <input
                  required
                  type="datetime-local"
                  name="departure"
                  value={form.departure}
                  onChange={update}
                />
              </label>
              <label>
                <span>
                  Load weight <small>pounds</small>
                </span>
                <div className="input-unit">
                  <input
                    required
                    type="number"
                    min="0"
                    max="200000"
                    step="any"
                    name="load_lb"
                    value={form.load_lb}
                    onChange={update}
                  />
                  <span>lb</span>
                </div>
              </label>
              <fieldset>
                <legend>Weather checkpoint spacing</legend>
                <div className="segmented">
                  {[10, 25, 50].map((spacing) => (
                    <button
                      key={spacing}
                      type="button"
                      aria-pressed={form.spacing_miles === spacing}
                      className={form.spacing_miles === spacing ? 'active' : ''}
                      onClick={() => setForm((current) => ({ ...current, spacing_miles: spacing }))}
                    >
                      {spacing}
                      <small> mi</small>
                    </button>
                  ))}
                </div>
              </fieldset>
              <button className="primary-button" disabled={busy} type="submit">
                {busy ? (
                  <>
                    <span className="spinner" />
                    Analyzing…
                  </>
                ) : (
                  'Find safest route'
                )}
              </button>
              <p className="form-footnote">
                Live routing & hourly weather. Longer trips may take a minute.
              </p>
              {error && (
                <div className="error-message" role="alert">
                  <strong>Couldn’t complete analysis</strong>
                  <p>{error}</p>
                </div>
              )}
            </form>
            <section className="route-options" aria-labelledby="routes-title" aria-busy={busy}>
              <div className="section-title">
                <h2 id="routes-title">Compare routes</h2>
                <span className="count-label">{plan ? '3 OPTIONS' : 'AWAITING TRIP'}</span>
              </div>
              {dirty && (
                <p className="notice" role="status">
                  Trip changed. Analyze again to update these results.
                </p>
              )}
              {plan ? (
                <>
                  {plan.routes.map((option) => (
                    <button
                      type="button"
                      key={option.id}
                      className={`route-card ${selected === option.id ? 'selected' : ''}`}
                      aria-pressed={selected === option.id}
                      onClick={() => selectRoute(option.id)}
                    >
                      <div className="route-card-top">
                        <strong>
                          <span className={`route-line route-line-${option.id}`} />
                          {option.name}
                        </strong>
                        {option.id === plan.recommended_route_id ? (
                          <span className="recommended-tag">RECOMMENDED</span>
                        ) : (
                          <RiskBadge risk={option.summary.max_risk} />
                        )}
                      </div>
                      <div className="route-main-stats">
                        <b>{duration(option.summary.duration_seconds)}</b>
                        <span>{number(option.summary.distance_miles)} miles</span>
                      </div>
                      <div className="risk-bar" aria-hidden="true">
                        {RISK_NAMES.map((name, index) => (
                          <span
                            key={name}
                            style={{
                              width: `${(option.summary.risk_miles[name] / option.summary.distance_miles) * 100}%`,
                              background: COLORS[index],
                            }}
                          />
                        ))}
                      </div>
                      <div className="route-minor-stats">
                        <span>
                          Severe <b>{number(option.summary.risk_miles.Severe, 1)} mi</b>
                        </span>
                        <span>
                          High <b>{number(option.summary.risk_miles.High, 1)} mi</b>
                        </span>
                        <span>
                          Avg <b>{number(option.summary.average_risk, 2)}/4</b>
                        </span>
                      </div>
                      {!option.summary.eligible && (
                        <p className="blocked-note">No Travel · excluded from recommendation</p>
                      )}
                      {option.via_detour && (
                        <p className="detour-note">Alternative via a routed corridor detour</p>
                      )}
                    </button>
                  ))}
                  <p
                    className={`recommendation-note ${plan.recommended_route_id ? '' : 'blocked-note'}`}
                  >
                    {plan.recommendation_reason}
                  </p>
                </>
              ) : (
                <p className="empty-routes">
                  Enter a trip to compare three road routes by weather risk and travel time.
                </p>
              )}
            </section>
          </aside>
          <section className="map-column">
            <div className="map-panel panel">
              <div className="map-toolbar">
                <div>
                  <h2>{plan ? `${plan.origin.name} → ${plan.destination.name}` : 'Route map'}</h2>
                </div>
                <button
                  className="text-button"
                  type="button"
                  onClick={() => setFit((value) => value + 1)}
                >
                  ⌖ Fit routes
                </button>
              </div>
              <div className="map-view">
                <RouteMap
                  plan={plan}
                  selected={selected}
                  onSelect={selectRoute}
                  mode={mode}
                  hour={hour}
                  checkpoint={checkpoint}
                  fit={fit}
                />
                {!plan && (
                  <div className="map-empty-note">Your routes and weather will appear here.</div>
                )}
                {busy && (
                  <div className="map-loading" role="status">
                    <span className="spinner" />
                    <strong>Fetching routes and weather</strong>
                    <span>Longer trips can take up to a minute.</span>
                  </div>
                )}
              </div>
              <div className="map-legend">
                <span className="legend-title">WEATHER RISK</span>
                {RISK_NAMES.map((name, index) => (
                  <span key={name}>
                    <i style={{ background: COLORS[index] }} />
                    {name}
                  </span>
                ))}
              </div>
              <div className="forecast-controls">
                <div className="forecast-heading">
                  <div>
                    <h3>Corridor weather</h3>
                    <p>
                      {mode === 'eta'
                        ? 'Checkpoint weather at the truck’s estimated arrival.'
                        : plan
                          ? `All route corridors · forecast for ${time(plan.corridor_times[hour])}`
                          : 'Analyze a trip to explore the forecast.'}
                    </p>
                  </div>
                  <div className="mode-switch">
                    <button
                      type="button"
                      className={mode === 'eta' ? 'active' : ''}
                      aria-pressed={mode === 'eta'}
                      onClick={() => setMode('eta')}
                    >
                      At ETA
                    </button>
                    <button
                      type="button"
                      className={mode === 'corridor' ? 'active' : ''}
                      aria-pressed={mode === 'corridor'}
                      onClick={() => setMode('corridor')}
                    >
                      0–48 hours
                    </button>
                  </div>
                </div>
                <div className={`timeline ${mode === 'corridor' ? '' : 'inactive'}`}>
                  <div className="slider-wrap">
                    <input
                      type="range"
                      min="0"
                      max="48"
                      step="1"
                      value={hour}
                      disabled={!plan || mode !== 'corridor'}
                      onChange={(event) => setHour(Number(event.target.value))}
                      aria-label="Corridor forecast hours after departure"
                      aria-valuetext={`${hour} hours after departure`}
                    />
                    <div className="slider-labels">
                      {[0, 12, 24, 36, 48].map((value) => (
                        <span key={value}>+{value}h</span>
                      ))}
                    </div>
                  </div>
                  <output className="hour-output">
                    +{hour}
                    <small> hours</small>
                  </output>
                </div>
                <p className="forecast-footnote">
                  Hours after departure. Colored halos show forecast risk at sampled checkpoints on
                  all three routes; they are not radar.
                </p>
              </div>
            </div>
            {route ? (
              <section className="checkpoints panel">
                <div className="section-title">
                  <div>
                    <p className="eyebrow">
                      {route.name.toUpperCase()} · {route.checkpoints.length} CHECKPOINTS
                    </p>
                    <h2>Conditions along the way</h2>
                  </div>
                  <RiskBadge risk={route.summary.max_risk} />
                </div>
                <div className="trip-summary">
                  <span>
                    Arrival <b>{time(route.checkpoints.at(-1).eta)}</b>
                  </span>
                  <span>
                    Load <b>{number(plan.load_lb)} lb</b>
                  </span>
                  <span>
                    Spacing <b>{plan.spacing_miles} mi</b>
                  </span>
                </div>
                <p className="table-hint">
                  Select a checkpoint to locate it. Times use your device timezone.
                </p>
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Checkpoint</th>
                        <th>ETA</th>
                        <th>Wind</th>
                        <th>Rain</th>
                        <th>Snow</th>
                        <th>Risk</th>
                      </tr>
                    </thead>
                    <tbody>
                      {route.checkpoints.map((point) => (
                        <tr key={point.id} className={checkpoint?.id === point.id ? 'focused' : ''}>
                          <td>
                            <button
                              type="button"
                              className="checkpoint-button"
                              onClick={() => {
                                setMode('eta')
                                setCheckpoint({ ...point })
                              }}
                            >
                              {point.id === 0
                                ? 'Origin'
                                : point.id === route.checkpoints.length - 1
                                  ? 'Destination'
                                  : `Checkpoint ${point.id}`}
                              <small>{number(point.mile, 1)} mi</small>
                            </button>
                          </td>
                          <td>{time(point.eta)}</td>
                          <td>
                            {number(point.wind_mph, 1)} <small>mph</small>
                          </td>
                          <td>
                            {number(point.rain_in, 3)} <small>in/hr</small>
                          </td>
                          <td>
                            {number(point.snow_in, 3)} <small>in/hr</small>
                          </td>
                          <td>
                            <RiskBadge risk={point.risk} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}
          </section>
        </div>
        <details className="rules-panel">
          <summary>
            How weather risk and recommendations work <span>+</span>
          </summary>
          <div className="rules-content">
            <div>
              <h3>Checkpoint thresholds</h3>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Condition</th>
                      {RISK_NAMES.map((name) => (
                        <th key={name}>{name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <th>Wind · mph</th>
                      <td>&lt;25</td>
                      <td>25–&lt;35</td>
                      <td>35–&lt;45</td>
                      <td>45–&lt;55</td>
                      <td>≥55</td>
                    </tr>
                    <tr>
                      <th>Rain · in/hr</th>
                      <td>&lt;0.10</td>
                      <td>0.10–0.25</td>
                      <td>&gt;0.25–0.50</td>
                      <td>&gt;0.50–1.00</td>
                      <td>&gt;1.00</td>
                    </tr>
                    <tr>
                      <th>Snow · in/hr</th>
                      <td>&lt;0.5</td>
                      <td>0.5–1.0</td>
                      <td>&gt;1.0–2.0</td>
                      <td>&gt;2.0–3.0</td>
                      <td>&gt;3.0</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p>
                The PDF shares some rain/snow endpoints. A shared endpoint belongs to the lower
                band. Wind bands continue to the next integer threshold. The worst condition
                determines checkpoint risk.
              </p>
            </div>
            <div>
              <h3>Load & selection</h3>
              <ul>
                <li>Wind ≥55 mph: No Travel for every load.</li>
                <li>Wind 45–&lt;55 mph and load &gt;30,000 lb: No Travel.</li>
                <li>Wind 35–&lt;45 mph and load &gt;40,000 lb: Severe.</li>
                <li>
                  Among eligible routes: fewest Severe miles, then High miles, then lowest
                  distance-weighted risk, then shortest travel time.
                </li>
              </ul>
              <p>
                Scores: Low 0, Moderate 1, High 2, Severe 3, No Travel 4. Each checkpoint describes
                the road segment ahead. Forecasts use the hour ending at or just after the ETA.
              </p>
            </div>
          </div>
        </details>
      </main>
      <footer>
        <p>
          Roads: OSRM & OpenStreetMap · Geocoding: Photon · Weather:{' '}
          <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">
            Open-Meteo
          </a>
        </p>
        <small>Planning aid · Standard driving routes; no truck restriction checks.</small>
      </footer>
    </div>
  )
}
