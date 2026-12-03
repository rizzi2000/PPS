import { useEffect, useRef, useState } from 'react'
import { Minimize2, Table2, LineChart, Play, Pause, RotateCcw, Headphones, AlertTriangle, X } from 'lucide-react'
import { EmotionBars, ShareBar, Tile, Trend } from './charts'
import { useMetricsData } from '../useMetricsData'
import { fmtTime, roleClass, SERIES } from '../utils'

const PRE_ROLL = 2     // segundos de contexto antes del enunciado
const POST_ROLL = 2    // y después
const MIN_WINDOW = 8   // nunca menos que esto en total

/**
 * Vista ampliada de métricas.
 *
 * El panel de la barra lateral sirve para mirar de reojo; acá es donde se
 * analiza: los gráficos ocupan el ancho real, comparten cursor temporal, se
 * pueden acotar a un tramo con el selector inferior, y cada punto es
 * navegable hacia ese momento del audio.
 *
 * Esta vista tapa al reproductor principal, así que tocar un punto (o un
 * elemento de las listas) no basta con mover el audio: se abre un panel al
 * costado con ese fragmento y un botón de play. No arranca solo; escuchar o
 * no lo decide el profesional.
 */
export default function MetricsLab({
  segments, stats, roles, names, duration, currentTime, onSeek, onClose,
  playing, onPlay, onPause,
}) {
  const [speaker, setSpeaker] = useState(null)
  const [view, setView] = useState('graficos')
  const [cue, setCue] = useState(null)
  const [stopAtEnd, setStopAtEnd] = useState(true)
  // Sólo cortamos al final si la reproducción arrancó desde el panel; si el
  // usuario siguió de largo una vez, no lo frenamos de nuevo.
  const armed = useRef(false)
  const m = useMetricsData(segments, stats, roles, speaker)

  // Muchos enunciados duran uno o dos segundos: escuchados solos no se
  // entienden. Se reproduce una ventana con contexto antes y después.
  const listen = (item) => {
    if (!item) return
    onPause?.()
    armed.current = false
    const from = Math.max(0, item.start - PRE_ROLL)
    const to = Math.min(duration || Infinity,
      Math.max(item.end + POST_ROLL, from + MIN_WINDOW))
    const next = { ...item, from, to }
    setCue(next)
    onSeek(next.from)
  }

  const playCue = () => {
    if (!cue) return
    if (currentTime < cue.from || currentTime >= cue.to - 0.05) onSeek(cue.from)
    armed.current = true
    onPlay?.()
  }

  useEffect(() => {
    if (playing && cue && stopAtEnd && armed.current && currentTime >= cue.to) {
      armed.current = false
      onPause?.()
    }
  }, [currentTime, playing, cue, stopAtEnd, onPause])

  // Escape cierra; mientras está abierto el fondo no debe scrollear.
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = prev
    }
  }, [onClose])

  const st = m.targetStats

  return (
    <div className="lab-overlay" role="dialog" aria-modal="true" aria-label="Análisis de métricas">
      <div className="lab">
        <header className="lab-head">
          <div>
            <h2>Análisis de métricas</h2>
            <p>Medidas sobre la señal de audio · normalizadas contra la línea de base de cada hablante</p>
          </div>

          <div className="spacer" />

          {m.speakers.length > 1 && (
            <div className="seg" role="group" aria-label="Hablante analizado">
              {m.speakers.map((k) => (
                <button key={k} aria-pressed={m.target === k} onClick={() => setSpeaker(k)}>
                  <span className="dot" style={{ background: `var(--spk-${roleClass(roles[k])})`,
                    display: 'inline-block', marginRight: 6, verticalAlign: -1 }} />
                  {names[k]}
                </button>
              ))}
            </div>
          )}

          <div className="seg" role="group" aria-label="Vista">
            <button aria-pressed={view === 'graficos'} onClick={() => setView('graficos')}>
              <LineChart size={13} style={{ verticalAlign: -2, marginRight: 5 }} />Gráficos
            </button>
            <button aria-pressed={view === 'tabla'} onClick={() => setView('tabla')}>
              <Table2 size={13} style={{ verticalAlign: -2, marginRight: 5 }} />Datos
            </button>
          </div>

          <button className="btn ghost icon" onClick={onClose} aria-label="Cerrar (Esc)">
            <Minimize2 size={17} />
          </button>
        </header>

        <div className="lab-body">
          {!m.hasData && (
            <p className="empty">No hay suficientes datos de este hablante para analizar.</p>
          )}

          {m.legacy && (
            <p className="legacy-note" style={{ gridColumn: '1 / -1' }}>
              Esta sesión se analizó antes de separar velocidad e intensidad.
              Los valores se leen del formato anterior, donde la velocidad venía
              mezclada con las pausas, así que son aproximados. Reprocesá el
              audio para obtener las métricas actuales.
            </p>
          )}

          {m.hasData && st && (
            <div className="tiles lab-tiles">
              <Tile label="Tiempo de habla" value={fmtTime(st.talk_time)} hint={`${st.talk_share}% de la sesión`} />
              <Tile label="Ritmo medio" value={st.avg_rate} unit="síl/s"
                    hint={st.avg_rate < 5 ? 'por debajo de lo típico'
                        : st.avg_rate > 7 ? 'por encima de lo típico' : 'dentro de lo típico (5–7)'} />
              <Tile label="Tono medio" value={st.f0_median || '—'} unit={st.f0_median ? 'Hz' : ''} />
              <Tile label="Pausa en el turno" value={Math.round(st.avg_pause_ratio * 100)} unit="%"
                    hint="proporción de silencio" />
              <Tile label="Turnos" value={st.turns} hint={`${st.words} palabras`} />
              <Tile label="Pausas prolongadas" value={m.blocks.length} tone={m.blocks.length ? 'alert' : null}
                    hint="silencios ≥ 2 s" />
            </div>
          )}

          {m.hasData && view === 'graficos' && (
            <>
              <div className="lab-charts">
                <section className="lab-chart">
                  <header>
                    <h3>Velocidad del habla</h3>
                    <p>Comparada con la forma habitual de hablar de esta persona en la sesión</p>
                  </header>
                  <Trend data={m.data} series={SERIES.velocidad} duration={duration}
                         currentTime={currentTime} onSeek={(t, d) => listen(d)} highlight={cue} height={190}
                         band={[-0.8, 0.8, 'lo habitual en esta persona']} zero blocks={m.blocks} />
                </section>

                <section className="lab-chart">
                  <header>
                    <h3>Intensidad de la voz</h3>
                    <p>Cuánto sube el volumen y el tono. Indica activación, no una emoción concreta</p>
                  </header>
                  <Trend data={m.data} series={SERIES.intensidad} duration={duration}
                         currentTime={currentTime} onSeek={(t, d) => listen(d)} highlight={cue} height={190}
                         band={[-0.8, 0.8, 'lo habitual en esta persona']} zero />
                </section>

                <section className="lab-chart">
                  <header>
                    <h3>Sílabas por segundo</h3>
                    <p>Velocidad de articulación: sílabas por segundo sin contar los silencios. Arrastrá la barra de abajo para acotar el tramo</p>
                  </header>
                  <Trend data={m.data} series={SERIES.rate} duration={duration}
                         currentTime={currentTime} onSeek={(t, d) => listen(d)} highlight={cue} height={210}
                         band={[5, 7, 'típico en español rioplatense']} brush />
                </section>
              </div>

              <div className="lab-side">
                <CuePanel cue={cue} currentTime={currentTime} playing={playing}
                          onPlay={playCue} onPause={onPause} onRestart={() => listen(cue)}
                          onClose={() => { onPause?.(); setCue(null) }}
                          stopAtEnd={stopAtEnd} setStopAtEnd={setStopAtEnd} />

                {m.blocks.length > 0 && (
                  <section className="lab-block">
                    <h3><AlertTriangle size={13} style={{ verticalAlign: -2, marginRight: 6,
                         color: 'var(--critical)' }} />Pausas prolongadas identificadas</h3>
                    <p className="muted">Silencios de 2 s o más sin que cambie el hablante, verificados sobre la señal. Son mediciones, no una evaluación clínica.</p>
                    <ul className="jump-list">
                      {m.blocks.slice(0, 8).map((b) => (
                        <li key={b.start}>
                          <button onClick={() => listen(b)}>
                            <Play size={11} fill="currentColor" />
                            <span className="ts">{fmtTime(b.start)}</span>
                            <span className="dur">{b.pausa}s</span>
                            <span className="txt">{b.texto?.slice(0, 44)}…</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}

                {m.gaps.length > 0 && (
                  <section className="lab-block">
                    <h3><AlertTriangle size={13} style={{ verticalAlign: -2, marginRight: 6,
                         color: 'var(--warning)' }} />Transcripción incompleta</h3>
                    <p className="muted">
                      Tramos con audio audible que el reconocedor no transcribió.
                      Las métricas de esos momentos no existen.
                    </p>
                    <ul className="jump-list">
                      {m.gaps.slice(0, 6).map((g) => (
                        <li key={g.start}>
                          <button onClick={() => listen({ start: Math.max(0, g.start - g.dur), end: g.start, gap: true })}>
                            <Play size={11} fill="currentColor" />
                            <span className="ts">{fmtTime(Math.max(0, g.start - g.dur))}</span>
                            <span className="dur">{g.dur}s sin texto</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}

                <section className="lab-block">
                  <h3>Momentos destacados</h3>
                  <p className="muted">Lo más lento y lo más rápido de la sesión.</p>
                  <ul className="jump-list">
                    {[
                      ['Más lento', m.extremes.lento],
                      ['Más rápido', m.extremes.rapido],
                      ['Pausa más larga', m.extremes.pausaMax],
                    ].filter(([, d]) => d).map(([label, d]) => (
                      <li key={label}>
                        <button onClick={() => listen(d)}>
                          <Play size={11} fill="currentColor" />
                          <span className="ts">{fmtTime(d.start)}</span>
                          <span className="dur">{label}</span>
                          <span className="txt">{d.texto?.slice(0, 40)}…</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>

                {m.emotions.length > 0 && (
                  <section className="lab-block">
                    <h3>Emociones</h3>
                    <p className="muted">Clasificadas sobre el texto, no sobre la voz.</p>
                    <EmotionBars emotions={m.emotions} />
                  </section>
                )}

                <section className="lab-block">
                  <h3>Reparto del habla</h3>
                  <ShareBar stats={stats} roles={roles} names={names}
                            roleClass={roleClass} fmt={fmtTime} />
                </section>
              </div>
            </>
          )}

          {m.hasData && view === 'tabla' && (
            <div className="lab-table">
              {cue && (
                <CuePanel cue={cue} currentTime={currentTime} playing={playing}
                          onPlay={playCue} onPause={onPause} onRestart={() => listen(cue)}
                          onClose={() => { onPause?.(); setCue(null) }}
                          stopAtEnd={stopAtEnd} setStopAtEnd={setStopAtEnd} />
              )}
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Inicio</th><th>Velocidad</th><th>Intensidad</th>
                      <th className="num">Ritmo</th><th className="num">Silencio</th>
                      <th className="num">Tono</th><th>Estado</th><th>Emoción</th><th>Texto</th>
                    </tr>
                  </thead>
                  <tbody>
                    {m.data.map((d) => (
                      <tr key={d.start} onClick={() => listen(d)}
                          className={`clickable${cue?.start === d.start ? ' selected' : ''}`}>
                        <td className="num">{fmtTime(d.start)}</td>
                        <td>{d.velLabel}</td>
                        <td>{d.intLabel}</td>
                        <td className="num">{d.rate}</td>
                        <td className="num">{d.pausa || '—'}</td>
                        <td className="num">{d.f0 || '—'}</td>
                        <td>{d.label !== 'Normal'
                          ? <span className={`chip ${d.label === 'Bloqueo' ? 'critical' : 'warn'}`}>{d.label}</span>
                          : <span className="muted">Normal</span>}</td>
                        <td>{d.emocion}</td>
                        <td className="txt-cell">{d.texto}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted" style={{ marginTop: 10, fontSize: 12 }}>
                Clic en cualquier fila para escuchar ese fragmento.
              </p>
            </div>
          )}
        </div>
      </div>

      <button className="lab-backdrop" onClick={onClose} aria-label="Cerrar análisis">
        <X size={18} />
      </button>
    </div>
  )
}

/**
 * Reproductor del fragmento elegido. Controla el mismo audio que el
 * reproductor principal, así al cerrar la vista ampliada todo queda en sync.
 */
function CuePanel({
  cue, currentTime, playing, onPlay, onPause, onRestart, onClose, stopAtEnd, setStopAtEnd,
}) {
  if (!cue) {
    return (
      <section className="lab-block cue-panel empty-cue">
        <h3><Headphones size={13} style={{ verticalAlign: -2, marginRight: 6 }} />Escuchar un momento</h3>
        <p className="muted">
          Tocá un punto de cualquier gráfico, o un elemento de las listas, para
          escuchar ese fragmento acá sin cerrar las métricas.
        </p>
      </section>
    )
  }

  const len = Math.max(0.1, cue.end - cue.start)
  const span = Math.max(0.1, cue.to - cue.from)
  const inside = currentTime >= cue.from && currentTime <= cue.to
  const pct = inside ? Math.min(100, ((currentTime - cue.from) / span) * 100)
    : currentTime > cue.to ? 100 : 0
  // Dónde cae el enunciado dentro de la ventana que se escucha.
  const mark = { left: `${((cue.start - cue.from) / span) * 100}%`,
                 width: `${(len / span) * 100}%` }

  return (
    <section className="lab-block cue-panel" aria-live="polite">
      <div className="cue-head">
        <h3><Headphones size={13} style={{ verticalAlign: -2, marginRight: 6 }} />Momento seleccionado</h3>
        <button className="btn ghost icon" onClick={onClose} aria-label="Cerrar fragmento">
          <X size={14} />
        </button>
      </div>

      <div className="cue-time">
        {fmtTime(cue.start)} – {fmtTime(cue.end)}
        <span className="muted"> · {len.toFixed(1)} s</span>
      </div>
      <div className="cue-window muted">
        Se escucha de {fmtTime(cue.from)} a {fmtTime(cue.to)}, con contexto antes y después.
      </div>

      <div className="cue-tags">
        {cue.gap && <span className="chip warn">Sin transcribir</span>}
        {cue.velLabel && cue.velLabel !== 'Normal' && <span className="chip">{cue.velLabel}</span>}
        {cue.intLabel && cue.intLabel !== 'Normal' && <span className="chip">Intensidad {cue.intLabel.toLowerCase()}</span>}
        {cue.blocked && <span className="chip critical">Pausa prolongada {cue.pausa}s</span>}
        {cue.emocion && cue.emocion !== 'Neutral' && <span className="chip">{cue.emocion}</span>}
      </div>

      <p className="cue-text">
        {cue.gap ? 'Tramo con voz que el reconocedor no transcribió.' : (cue.texto || '—')}
      </p>

      <div className="cue-progress" aria-hidden="true">
        <span className="cue-mark" style={mark} />
        <div style={{ width: `${pct}%` }} />
      </div>

      <div className="cue-controls">
        {playing
          ? <button className="btn primary" onClick={onPause}><Pause size={14} /> Pausar</button>
          : <button className="btn primary" onClick={onPlay}><Play size={14} fill="currentColor" /> Reproducir</button>}
        <button className="btn ghost" onClick={onRestart}><RotateCcw size={14} /> Desde el inicio</button>
      </div>

      <label className="cue-stop">
        <input type="checkbox" checked={stopAtEnd} onChange={(e) => setStopAtEnd(e.target.checked)} />
        Detener al terminar la ventana
      </label>
    </section>
  )
}
