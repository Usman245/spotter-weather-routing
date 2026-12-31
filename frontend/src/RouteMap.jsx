import { useEffect, useRef, useState } from 'react'
import { COLORS, RISK_NAMES, ROUTE_COLORS, duration, number, time } from './format.js'

// Two soft halos per sample, sized in screen pixels so the corridor stays a
// visible band at every zoom level. Neighbouring halos overlap and blend.
const HALOS = [
  [22, 0.14],
  [12, 0.22],
]

function popup(title, lines) {
  const container = document.createElement('div')
  container.className = 'weather-popup'
  const heading = document.createElement('strong')
  heading.textContent = title
  container.append(heading)
  for (const line of lines) {
    const paragraph = document.createElement('p')
    paragraph.textContent = line
    container.append(paragraph)
  }
  return container
}

function toLatLng([longitude, latitude]) {
  return [latitude, longitude]
}

export default function RouteMap({ plan, selected, onSelect, mode, hour, checkpoint, fit }) {
  const element = useRef(null)
  const map = useRef(null)
  const roads = useRef(null)
  const weatherLayer = useRef(null)
  const markers = useRef(new Map())
  const corridor = useRef([])
  const hourRef = useRef(hour)
  const selectCallback = useRef(onSelect)
  const [tileError, setTileError] = useState(false)
  useEffect(() => {
    selectCallback.current = onSelect
  }, [onSelect])

  useEffect(() => {
    if (!window.L) return
    const leaflet = window.L
    const instance = leaflet
      .map(element.current, { preferCanvas: true, scrollWheelZoom: false })
      .setView([38.4, -88], 5)
    map.current = instance
    leaflet
      .tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        maxZoom: 18,
      })
      .on('tileerror', () => setTileError(true))
      .on('tileload', () => setTileError(false))
      .addTo(instance)
    instance.createPane('weather')
    instance.getPane('weather').style.zIndex = '350'
    roads.current = leaflet.layerGroup().addTo(instance)
    weatherLayer.current = leaflet.layerGroup().addTo(instance)
    const resize = new ResizeObserver(() => instance.invalidateSize())
    resize.observe(element.current)
    return () => {
      resize.disconnect()
      instance.remove()
      map.current = null
    }
  }, [])

  // Fit all three routes when a new plan arrives or "Fit routes" is pressed.
  useEffect(() => {
    if (!map.current || !plan) return
    map.current.fitBounds(
      window.L.latLngBounds(
        plan.routes.flatMap((route) => route.geometry.coordinates.map(toLatLng)),
      ),
      { padding: [35, 35], maxZoom: 11 },
    )
  }, [plan, fit])

  // Route lines, plus checkpoint markers in "At ETA" mode.
  useEffect(() => {
    if (!map.current || !plan) return
    const leaflet = window.L
    roads.current.clearLayers()
    markers.current.clear()
    // Draw the selected route last so it sits on top.
    const orderedRoutes = [...plan.routes].sort(
      (first, second) => Number(first.id === selected) - Number(second.id === selected),
    )
    for (const route of orderedRoutes) {
      const active = route.id === selected
      const points = route.geometry.coordinates.map(toLatLng)
      leaflet
        .polyline(points, { color: 'white', weight: active ? 9 : 6, opacity: 0.95 })
        .addTo(roads.current)
      leaflet
        .polyline(points, {
          color: ROUTE_COLORS[route.id - 1],
          weight: active ? 5 : 3,
          opacity: active ? 1 : 0.65,
        })
        .on('click', () => selectCallback.current(route.id))
        .bindTooltip(
          `${route.name} · ${number(route.summary.distance_miles)} mi · ${duration(route.summary.duration_seconds)} · ${RISK_NAMES[route.summary.max_risk]}`,
        )
        .bindPopup(
          popup(route.name, [
            `${number(route.summary.distance_miles)} miles · ${duration(route.summary.duration_seconds)}`,
            `Severe: ${number(route.summary.risk_miles.Severe, 1)} mi · High: ${number(route.summary.risk_miles.High, 1)} mi`,
            `Average risk: ${number(route.summary.average_risk, 2)}/4`,
            route.summary.eligible ? 'Eligible for recommendation' : 'No Travel · excluded',
          ]),
        )
        .addTo(roads.current)
      if (mode !== 'eta') continue
      for (const point of route.checkpoints) {
        const marker = leaflet
          .circleMarker(toLatLng(point.coordinates), {
            radius: active ? 6 : 4,
            color: '#fff',
            weight: active ? 2 : 1,
            fillColor: COLORS[point.risk],
            fillOpacity: active ? 1 : 0.7,
          })
          .bindTooltip(`${route.name} · mile ${number(point.mile, 1)} · ${RISK_NAMES[point.risk]}`)
          .bindPopup(
            popup(`${route.name} · checkpoint ${point.id}`, [
              `Mile ${number(point.mile, 1)} · ${RISK_NAMES[point.risk]}`,
              `ETA: ${time(point.eta)}`,
              `Forecast hour: ${time(point.forecast_time)}`,
              `Wind ${number(point.wind_mph, 1)} mph · ${number(point.temperature_f)}°F`,
              `Rain ${number(point.rain_in, 3)} in/hr · Snow ${number(point.snow_in, 3)} in/hr`,
            ]),
          )
          .addTo(roads.current)
        if (active) markers.current.set(point.id, marker)
      }
    }
  }, [plan, selected, mode])

  // Corridor heatmap: layers are created once per plan. Moving the slider only
  // recolors the samples whose risk changed (see paintCorridor), so scrubbing
  // never rebuilds the map.
  useEffect(() => {
    if (!map.current || !plan) return
    const leaflet = window.L
    weatherLayer.current.clearLayers()
    corridor.current = []
    if (mode !== 'corridor') return
    corridor.current = plan.corridor.map((sample) => {
      const location = toLatLng(sample.coordinates)
      const halos = HALOS.map(([radius, opacity]) =>
        leaflet
          .circleMarker(location, {
            radius,
            pane: 'weather',
            stroke: false,
            fillOpacity: opacity,
            interactive: false,
          })
          .addTo(weatherLayer.current),
      )
      const content = () => {
        const weather = sample.forecast[hourRef.current]
        return popup(`Corridor · +${hourRef.current} hours`, [
          `${RISK_NAMES[weather.risk]} · ${time(plan.corridor_times[hourRef.current])}`,
          `Wind ${number(weather.wind_mph, 1)} mph · ${number(weather.temperature_f)}°F`,
          `Rain ${number(weather.rain_in, 3)} in/hr · Snow ${number(weather.snow_in, 3)} in/hr`,
          'Risk uses the analyzed truck load.',
        ])
      }
      const dot = leaflet
        .circleMarker(location, { radius: 3, color: '#fff', weight: 1, fillOpacity: 0.95 })
        .bindTooltip(() => {
          const weather = sample.forecast[hourRef.current]
          return `+${hourRef.current}h · ${RISK_NAMES[weather.risk]} · ${number(weather.wind_mph, 1)} mph`
        })
        .bindPopup(content)
        .addTo(weatherLayer.current)
      return { sample, halos, dot, content, risk: null }
    })
    paintCorridor(corridor.current, hourRef.current)
  }, [plan, mode])

  useEffect(() => {
    hourRef.current = hour
    paintCorridor(corridor.current, hour)
  }, [hour])

  useEffect(() => {
    if (!map.current || !checkpoint || mode !== 'eta') return
    map.current.flyTo(toLatLng(checkpoint.coordinates), Math.max(9, map.current.getZoom()), {
      duration: 0.5,
    })
    markers.current.get(checkpoint.id)?.openPopup()
  }, [checkpoint, mode])

  return (
    <>
      <div
        className="leaflet-map"
        ref={element}
        role="region"
        aria-label="Interactive road routes and checkpoint weather map"
      />
      {!window.L && (
        <div className="map-error" role="alert">
          The map library could not load. Check access to unpkg.com and reload. Route summaries and
          checkpoint data remain available.
        </div>
      )}
      {tileError && (
        <div className="tile-warning" role="status">
          Map tiles are unavailable. Route and weather overlays remain available.
        </div>
      )}
    </>
  )
}

function paintCorridor(items, hour) {
  for (const item of items) {
    const risk = item.sample.forecast[hour].risk
    if (risk !== item.risk) {
      item.risk = risk
      for (const halo of item.halos) halo.setStyle({ fillColor: COLORS[risk] })
      item.dot.setStyle({ fillColor: COLORS[risk] })
    }
    if (item.dot.isPopupOpen()) item.dot.setPopupContent(item.content())
  }
}
