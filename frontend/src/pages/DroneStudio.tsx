import React, { useEffect, useState } from 'react';
import { api } from '../services/api';
import type { BatchIngestItemResult, DiseaseDiagnosis, DroneFlight, DroneScan, FarmPlot } from '../services/types';
import { DroneScanRadar } from '../components/drone/DroneScanRadar';
import {
  Plane,
  Upload,
  Sparkles,
  Calendar,
  Activity,
  X
} from 'lucide-react';
import { useLanguage } from '../context/LanguageContext';

export const DroneStudio: React.FC = () => {
  const { t } = useLanguage();
  const [plots, setPlots] = useState<FarmPlot[]>([]);
  const [selectedPlotId, setSelectedPlotId] = useState<string>('');
  const [activeFlight, setActiveFlight] = useState<DroneFlight | null>(null);
  const [scans, setScans] = useState<DroneScan[]>([]);
  const [currentDiagnosis, setCurrentDiagnosis] = useState<DiseaseDiagnosis | null>(null);
  const [currentScan, setCurrentScan] = useState<DroneScan | null>(null);
  const [isScanning, setIsScanning] = useState(false);
  const [remedyTab, setRemedyTab] = useState<'organic' | 'chemical'>('organic');
  const [batchSummaryText, setBatchSummaryText] = useState<string | null>(null);
  const [batchResults, setBatchResults] = useState<BatchIngestItemResult[]>([]);
  const [scanProgress, setScanProgress] = useState<{ done: number; total: number } | null>(null);

  // Batch upload state: a whole field flyover is a list of images, not one.
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const [altitude, setAltitude] = useState<number>(14.5);

  useEffect(() => {
    api.getPlots().then((list) => {
      setPlots(list);
      if (list.length > 0) {
        setSelectedPlotId(list[0].id);
        loadPlotScans(list[0].id);
      }
    });

    api.getFlights().then((flights) => {
      const ongoing = flights.find((f) => f.status === 'IN_PROGRESS');
      if (ongoing) setActiveFlight(ongoing);
    });
  }, []);

  const loadPlotScans = async (plotId: string, selectLatest = true) => {
    try {
      const scanList = await api.getPlotScans(plotId);
      setScans(scanList);
      if (selectLatest) {
        if (scanList.length > 0 && scanList[0].diagnosis) {
          setCurrentDiagnosis(scanList[0].diagnosis);
          setCurrentScan(scanList[0]);
        } else {
          setCurrentDiagnosis(null);
          setCurrentScan(null);
        }
      }
    } catch (err) {
      console.error(err);
    }
  };

  const handleSelectPlot = (plotId: string) => {
    setSelectedPlotId(plotId);
    setBatchSummaryText(null);
    setBatchResults([]);
    loadPlotScans(plotId);
  };

  const handleStartFlight = async () => {
    const plot = plots.find((p) => p.id === selectedPlotId);
    if (!plot) {
      alert('Select a plot first.');
      return;
    }
    try {
      // The flight's start position comes from the plot itself -- no manual
      // GPS entry needed. Per-photo position is later read from each
      // image's own EXIF geotag (or falls back to this same plot location).
      const flight = await api.startFlight({
        start_latitude: plot.latitude,
        start_longitude: plot.longitude,
        altitude_m: altitude,
      });
      setActiveFlight(flight);
    } catch (err) {
      console.error(err);
    }
  };

  const handleEndFlight = async () => {
    if (!activeFlight) return;
    try {
      await api.endFlight(activeFlight.id);
      setActiveFlight(null);
    } catch (err) {
      console.error(err);
    }
  };

  const handleFilesChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      setPendingFiles((prev) => [...prev, ...Array.from(e.target.files as FileList)]);
    }
  };

  const removePendingFile = (index: number) => {
    setPendingFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const selectedPlot = plots.find((p) => p.id === selectedPlotId);

  const handleRunBatchInference = async () => {
    if (!selectedPlotId) {
      alert('Please select a plot first.');
      return;
    }
    if (pendingFiles.length === 0) {
      alert('Add at least one soybean UAV image to the batch.');
      return;
    }

    const files = [...pendingFiles];
    setIsScanning(true);
    setBatchSummaryText(null);
    setBatchResults([]);
    setCurrentDiagnosis(null);
    setCurrentScan(null);
    setScanProgress({ done: 0, total: files.length });

    // One flight session groups the whole flyover. Images are sent one per
    // request so each request stays small and fast (important on small
    // hosts), results appear as they arrive, and one failure does not lose
    // the rest of the batch.
    let flightId = activeFlight?.id ?? null;
    let startedHere = false;
    if (!flightId && selectedPlot) {
      try {
        const flight = await api.startFlight({
          start_latitude: selectedPlot.latitude,
          start_longitude: selectedPlot.longitude,
          altitude_m: altitude,
        });
        flightId = flight.id;
        startedHere = true;
      } catch {
        flightId = null; // the backend then creates a session per request
      }
    }

    const collected: BatchIngestItemResult[] = [];
    let shownFirst = false;
    for (let k = 0; k < files.length; k++) {
      const file = files[k];
      try {
        const formData = new FormData();
        formData.append('plot_id', selectedPlotId);
        formData.append('altitude_m', altitude.toString());
        if (flightId) formData.append('flight_session_id', flightId);
        formData.append('images', file);
        const result = await api.ingestBatch(formData);
        collected.push(...result.results);
        const ok = result.results.find((r) => r.status === 'OK' && r.diagnosis);
        if (ok && !shownFirst) {
          if (ok.diagnosis) setCurrentDiagnosis(ok.diagnosis);
          if (ok.scan) setCurrentScan(ok.scan);
          shownFirst = true;
        }
      } catch (err: any) {
        collected.push({ filename: file.name, status: 'FAILED', error: err.message || 'Analysis failed' } as BatchIngestItemResult);
      }
      setBatchResults([...collected]);
      setScanProgress({ done: k + 1, total: files.length });
    }

    if (startedHere && flightId) {
      try { await api.endFlight(flightId); } catch { /* not critical */ }
    }

    const okResults = collected.filter((r) => r.status === 'OK' && r.diagnosis);
    const failed = collected.length - okResults.length;
    const rank: Record<string, number> = { CRITICAL: 3, MEDIUM: 2, LOW: 1 };
    const mostSevere = okResults
      .map((r) => r.diagnosis!.severity)
      .sort((a, b) => (rank[b] ?? 0) - (rank[a] ?? 0))[0];
    setBatchSummaryText(
      `${okResults.length}/${files.length} images processed` +
      (failed > 0 ? ` • ${failed} failed` : '') +
      (okResults.length > 0 ? ' • detected: Soybean' : '') +
      (mostSevere ? ` • most severe: ${mostSevere}` : '')
    );

    setPendingFiles((prev) => prev.filter((f) => !files.includes(f)));
    setIsScanning(false);
    setScanProgress(null);
    await loadPlotScans(selectedPlotId, false);
  };

  return (
    <div className="page-content">
      {/* Studio Header & Flight Status */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
        <div>
          <h1 style={{ fontSize: '1.85rem', fontWeight: 800, color: 'var(--text-primary)', letterSpacing: '-0.02em' }}>
            {t('drone_title', 'Autonomous Drone Studio & Field Vision AI')}
          </h1>
          <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem', marginTop: '4px' }}>
            {t('drone_desc', 'Upload a soybean flyover batch — trained UAV disease classification runs per photo, then an agricultural LLM generates treatment and containment guidance.')}
          </p>
        </div>

        {/* Flight Mission Controls */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          {activeFlight ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
              <div className="badge badge-success animate-pulse-glow">
                <Activity size={14} />
                <span>{t('flight_active', 'Flight Active')} ({activeFlight.session_code})</span>
              </div>
              <button onClick={handleEndFlight} className="btn-secondary" style={{ color: '#fca5a5', borderColor: 'rgba(239, 68, 68, 0.4)' }}>
                {t('end_flight', 'End Mission')}
              </button>
            </div>
          ) : (
            <button onClick={handleStartFlight} className="btn-primary">
              <Plane size={16} />
              <span>{t('start_flight', 'Initiate Drone Flight Mission')}</span>
            </button>
          )}
        </div>
      </div>

      {/* Flight Telemetry HUD */}
      <div className="glass-panel" style={{ padding: '16px 24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '20px', flexWrap: 'wrap' }}>
          <div>
            <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Plot GPS (from plot record)</div>
            <div className="font-mono" style={{ fontSize: '0.9rem', color: 'var(--brand-primary)', padding: '4px 0' }}>
              {selectedPlot ? `${selectedPlot.latitude.toFixed(4)}°N, ${selectedPlot.longitude.toFixed(4)}°E` : '—'}
            </div>
          </div>
          <div style={{ width: '1px', height: '24px', background: 'var(--glass-border)' }} />
          <div>
            <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Altitude AGL</div>
            <input
              type="number"
              step="0.5"
              value={altitude}
              onChange={(e) => setAltitude(parseFloat(e.target.value) || 15.0)}
              className="glass-input font-mono"
              style={{ width: '90px', padding: '4px 8px', fontSize: '0.9rem', color: 'var(--wheat-gold)' }}
            />
          </div>
          <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', maxWidth: '220px' }}>
            Per-photo GPS is read from each image's own EXIF geotag when present, otherwise falls back to the plot's location above.
          </div>
        </div>

        {/* Plot Selector */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <span style={{ fontSize: '0.82rem', color: 'var(--text-secondary)' }}>{t('target_plot', 'Target Plot')}:</span>
          <select
            className="glass-input"
            value={selectedPlotId}
            onChange={(e) => handleSelectPlot(e.target.value)}
            style={{ width: 'auto', padding: '6px 12px', fontSize: '0.85rem' }}
          >
            {plots.map((p) => (
              <option key={p.id} value={p.id} style={{ background: 'var(--palette-5)', color: '#fff' }}>
                {p.name} ({p.area_acres} ac)
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Main Studio Grid: Radar & Batch Ingestion + AI Diagnosis */}
      <div className="grid-2">
        {/* Left Card: Dynamic Scanning Radar & Batch Ingestion Hub */}
        <div className="glass-panel" style={{ padding: '28px', display: 'flex', flexDirection: 'column', gap: '20px' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--text-primary)' }}>
              {t('radar_title', 'Aerial Radar & Flyover Batch')}
            </h3>
            <span className="badge badge-info">AI Field Vision</span>
          </div>

          {/* Dynamic SVG Radar */}
          <DroneScanRadar
            isScanning={isScanning}
            severity={currentDiagnosis?.severity || 'MEDIUM'}
            quadrantLabel={currentDiagnosis?.affected_quadrant || 'North-East Canopy'}
          />

          <div style={{
            padding: '12px 14px',
            borderRadius: 'var(--radius-sm)',
            background: 'var(--brand-dim)',
            border: '1px solid var(--glass-border)',
            fontSize: '0.82rem',
            color: 'var(--text-secondary)',
            lineHeight: 1.5
          }}>
            <strong style={{ color: 'var(--text-primary)' }}>Soybean UAV model:</strong>{' '}
            Healthy · Mosaic · Rust · Semilooper Pest
            <div style={{ marginTop: '4px', fontSize: '0.75rem' }}>
              Each uploaded frame is classified by the trained EfficientNetB0 model; the
              resulting diagnosis and confidence are then passed to the agricultural LLM
              for treatment, medication guidance and containment recommendations.
            </div>
          </div>

          {/* Upload multiple files from a real flyover */}
          <div style={{
            border: '2px dashed var(--glass-border)',
            borderRadius: 'var(--radius-sm)',
            padding: '20px',
            textAlign: 'center',
            background: 'rgba(255, 255, 255, 0.02)',
            position: 'relative'
          }}>
            <input
              type="file"
              accept="image/*"
              multiple
              onChange={handleFilesChange}
              style={{ position: 'absolute', top: 0, left: 0, width: '100%', height: '100%', opacity: 0, cursor: 'pointer' }}
            />
            <Upload size={24} style={{ color: 'var(--brand-primary)', margin: '0 auto 8px' }} />
            <div style={{ fontSize: '0.85rem', color: 'var(--text-primary)', fontWeight: 500 }}>
              {t('upload_frame', 'Select every photo from this flyover pass — one upload, whole field')}
            </div>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)', marginTop: '4px' }}>
              {t('upload_sub', 'JPEG, PNG • Soybean UAV images • GPS read from each photo automatically')}
            </div>
          </div>

          {/* Pending batch preview */}
          {pendingFiles.length > 0 && (
            <div>
              <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '8px' }}>
                {pendingFiles.length} photo{pendingFiles.length > 1 ? 's' : ''} queued for this flyover:
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                {pendingFiles.map((file, i) => (
                  <div key={i} style={{ position: 'relative', width: '56px', height: '56px' }}>
                    <img
                      src={URL.createObjectURL(file)}
                      alt={file.name}
                      style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: '6px', border: '1px solid var(--glass-border-hover)' }}
                    />
                    <button
                      type="button"
                      onClick={() => removePendingFile(i)}
                      style={{ position: 'absolute', top: -6, right: -6, background: '#ef4444', borderRadius: '50%', width: '18px', height: '18px', border: 'none', color: '#fff', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center' }}
                    >
                      <X size={11} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Trigger AI Batch Analysis */}
          <button
            onClick={handleRunBatchInference}
            disabled={isScanning}
            className="btn-primary"
            style={{ width: '100%', padding: '12px' }}
          >
            <Sparkles size={18} />
            <span>{isScanning ? (scanProgress ? `Analysing ${Math.min(scanProgress.done + 1, scanProgress.total)} / ${scanProgress.total}…` : t('analyzing_btn', 'Analyzing flyover batch with AI...')) : t('analyze_btn', `Analyze Flyover Batch (${pendingFiles.length})`)}</span>
          </button>

          {batchSummaryText && (
            <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', textAlign: 'center' }}>
              {batchSummaryText}
            </div>
          )}

          {batchResults.length > 0 && (
            <div style={{
              borderTop: '1px solid var(--glass-border)',
              paddingTop: '16px'
            }}>
              <div style={{
                fontSize: '0.82rem',
                color: 'var(--text-primary)',
                fontWeight: 700,
                marginBottom: '10px'
              }}>
                ML Results — This Flyover
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                {batchResults.map((item, index) => {
                  const diagnosis = item.diagnosis;
                  return (
                    <div
                      key={`${item.filename}-${index}`}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'minmax(0, 1fr) auto auto',
                        gap: '10px',
                        alignItems: 'center',
                        padding: '10px',
                        border: '1px solid var(--glass-border)',
                        borderRadius: '8px',
                        background: 'rgba(255,255,255,0.02)'
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <div style={{
                          fontSize: '0.78rem',
                          color: 'var(--text-primary)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap'
                        }}>
                          {item.filename}
                        </div>
                        <div style={{ fontSize: '0.68rem', color: 'var(--text-muted)', marginTop: '2px' }}>
                          {item.status === 'OK' ? 'EfficientNetB0' : item.error || 'Analysis failed'}
                        </div>
                      </div>
                      <div style={{ fontSize: '0.78rem', fontWeight: 700, color: diagnosis ? 'var(--text-primary)' : '#f87171' }}>
                        {diagnosis?.disease_name || item.status}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <div style={{ fontSize: '0.75rem', fontFamily: 'monospace', color: 'var(--brand-primary)', minWidth: '64px', textAlign: 'right' }}>
                          {diagnosis ? `${diagnosis.confidence_score}%` : '—'}
                          {diagnosis?.raw_inference_metadata?.ml_low_confidence && (
                            <div style={{ fontSize: '0.62rem', color: 'var(--wheat-gold)', fontFamily: 'inherit' }}>low confidence</div>
                          )}
                        </div>
                        {diagnosis && item.scan && (
                          <button
                            type="button"
                            onClick={() => {
                              setCurrentDiagnosis(diagnosis);
                              setCurrentScan(item.scan!);
                            }}
                            className="btn-secondary"
                            style={{ padding: '4px 8px', fontSize: '0.68rem' }}
                          >
                            Inspect
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Right Card: AI Diagnosis & Prescription */}
        <div className="glass-panel" style={{ padding: '28px', display: 'flex', flexDirection: 'column', gap: '20px' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--text-primary)' }}>
              {t('diag_title', 'Field Vision Diagnosis')}
            </h3>
            {currentDiagnosis && (
              <span className={`badge badge-${currentDiagnosis.severity.toLowerCase() === 'critical' ? 'critical' : currentDiagnosis.severity.toLowerCase() === 'medium' ? 'warning' : 'success'}`}>
                {currentDiagnosis.severity} Severity
              </span>
            )}
          </div>

          {currentDiagnosis ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
              {/* Soybean model scope */}
              {currentScan && (
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
                  <div style={{ flex: 1, minWidth: '140px', background: 'rgba(255,255,255,0.03)', border: '1px solid var(--glass-border)', borderRadius: 'var(--radius-sm)', padding: '12px' }}>
                    <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Model Scope</div>
                    <div style={{ fontSize: '1rem', fontWeight: 700, color: 'var(--text-primary)' }}>
                      Soybean UAV Classifier
                    </div>
                    <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                      EfficientNetB0 • 4 learned conditions
                      {currentScan.crop_id ? ' • linked to your registered crop' : ' • crop record not linked'}
                    </div>
                  </div>
                </div>
              )}

              {/* Pathogen Title & Confidence */}
              <div style={{
                background: 'rgba(255, 255, 255, 0.03)',
                border: '1px solid var(--glass-border)',
                borderRadius: 'var(--radius-sm)',
                padding: '16px'
              }}>
                <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>
                  ML-Detected Condition
                </div>
                <div style={{ fontSize: '1.25rem', fontWeight: 700, color: 'var(--text-primary)', marginTop: '4px' }}>
                  {currentDiagnosis.disease_name}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginTop: '10px' }}>
                  <div style={{ flex: 1, height: '6px', background: 'rgba(255, 255, 255, 0.1)', borderRadius: '3px', overflow: 'hidden' }}>
                    <div style={{ width: `${currentDiagnosis.confidence_score}%`, height: '100%', background: 'var(--brand-primary)' }} />
                  </div>
                  <span className="font-mono" style={{ fontSize: '0.85rem', color: 'var(--brand-primary)', fontWeight: 600 }}>
                    {currentDiagnosis.confidence_score}% Confidence
                  </span>
                </div>
                <div style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', marginTop: '8px' }}>
                  Spatial Scope: <span style={{ color: 'var(--wheat-gold)' }}>{currentDiagnosis.affected_quadrant}</span>
                </div>
              </div>

              {/* Low-confidence warning */}
              {currentDiagnosis.raw_inference_metadata?.ml_low_confidence && (
                <div style={{
                  background: 'rgba(250, 204, 21, 0.08)',
                  border: '1px solid rgba(250, 204, 21, 0.4)',
                  borderRadius: 'var(--radius-sm)',
                  padding: '10px 12px',
                  fontSize: '0.8rem',
                  color: 'var(--wheat-gold)'
                }}>
                  Low confidence (below {currentDiagnosis.raw_inference_metadata?.ml_low_confidence_threshold ?? 60}%) — rescan this area or confirm in the field before treating.
                </div>
              )}

              {/* Explainability: Grad-CAM + class probabilities */}
              {(currentDiagnosis.raw_inference_metadata?.gradcam_url || currentDiagnosis.raw_inference_metadata?.ml_class_probabilities) && (
                <div style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid var(--glass-border)',
                  borderRadius: 'var(--radius-sm)',
                  padding: '16px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '12px'
                }}>
                  <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>
                    Why the model decided this
                  </div>
                  {currentDiagnosis.raw_inference_metadata?.gradcam_url && (
                    <div>
                      <div className="form-grid-2" style={{ gap: '8px' }}>
                        {currentScan?.image_path && (
                          <figure style={{ margin: 0 }}>
                            <img src={currentScan.image_path} alt="Original capture" style={{ width: '100%', borderRadius: '6px', display: 'block' }} />
                            <figcaption style={{ fontSize: '0.7rem', color: 'var(--text-muted)', marginTop: '4px' }}>Original capture</figcaption>
                          </figure>
                        )}
                        <figure style={{ margin: 0 }}>
                          <img src={currentDiagnosis.raw_inference_metadata.gradcam_url} alt="Grad-CAM heatmap" style={{ width: '100%', borderRadius: '6px', display: 'block' }} />
                          <figcaption style={{ fontSize: '0.7rem', color: 'var(--text-muted)', marginTop: '4px' }}>Grad-CAM attention (red = most influential)</figcaption>
                        </figure>
                      </div>
                      <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', marginTop: '6px' }}>
                        Highlights the regions that most influenced the prediction; it is an explanation aid, not a measured infected area.
                      </div>
                    </div>
                  )}
                  {currentDiagnosis.raw_inference_metadata?.ml_class_probabilities && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                      {Object.entries(currentDiagnosis.raw_inference_metadata.ml_class_probabilities as Record<string, number>)
                        .sort((a, b) => b[1] - a[1])
                        .map(([label, pct]) => (
                          <div key={label} style={{ display: 'grid', gridTemplateColumns: 'minmax(80px, 120px) minmax(40px, 1fr) auto', gap: '8px', alignItems: 'center' }}>
                            <span style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>{label.replace('_', ' ')}</span>
                            <div style={{ height: '6px', background: 'rgba(255, 255, 255, 0.1)', borderRadius: '3px', overflow: 'hidden' }}>
                              <div style={{ width: `${pct}%`, height: '100%', background: label === currentDiagnosis.disease_name ? 'var(--brand-primary)' : 'var(--text-muted)' }} />
                            </div>
                            <span className="font-mono" style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', textAlign: 'right' }}>{pct.toFixed(1)}%</span>
                          </div>
                        ))}
                    </div>
                  )}
                </div>
              )}

              {/* Remedy Toggle Switch */}
              <div>
                <div style={{ display: 'flex', background: 'rgba(255, 255, 255, 0.04)', borderRadius: 'var(--radius-sm)', padding: '4px', marginBottom: '12px' }}>
                  <button
                    type="button"
                    onClick={() => setRemedyTab('organic')}
                    style={{
                      flex: 1,
                      padding: '8px',
                      borderRadius: '6px',
                      border: 'none',
                      background: remedyTab === 'organic' ? 'var(--brand-dim)' : 'transparent',
                      color: remedyTab === 'organic' ? 'var(--brand-primary)' : 'var(--text-muted)',
                      fontWeight: 600,
                      fontSize: '0.85rem',
                      cursor: 'pointer'
                    }}
                  >
                    {t('organic_tab', '🌿 Organic / Bio-Remedy')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setRemedyTab('chemical')}
                    style={{
                      flex: 1,
                      padding: '8px',
                      borderRadius: '6px',
                      border: 'none',
                      background: remedyTab === 'chemical' ? 'var(--wheat-dim)' : 'transparent',
                      color: remedyTab === 'chemical' ? 'var(--wheat-gold)' : 'var(--text-muted)',
                      fontWeight: 600,
                      fontSize: '0.85rem',
                      cursor: 'pointer'
                    }}
                  >
                    {t('chemical_tab', '🧪 Agrochemical Formulation')}
                  </button>
                </div>

                <div style={{
                  padding: '16px',
                  borderRadius: 'var(--radius-sm)',
                  background: remedyTab === 'organic' ? 'var(--brand-dim)' : 'var(--wheat-dim)',
                  border: remedyTab === 'organic' ? '1px solid var(--glass-border-hover)' : '1px solid rgba(245, 158, 11, 0.3)',
                  fontSize: '0.88rem',
                  lineHeight: 1.5,
                  color: 'var(--text-primary)'
                }}>
                  {remedyTab === 'organic' ? currentDiagnosis.organic_remedy : currentDiagnosis.chemical_remedy}
                </div>
              </div>

              {/* 7-Day Field Action Protocol */}
              <div style={{
                background: 'rgba(255, 255, 255, 0.02)',
                border: '1px solid var(--glass-border)',
                borderRadius: 'var(--radius-sm)',
                padding: '16px'
              }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 600, fontSize: '0.85rem', color: 'var(--azure-info)' }}>
                  <Calendar size={16} />
                  <span>{t('protocol_7day', '7-Day Preventive Protocol')}</span>
                </div>
                <p style={{ fontSize: '0.84rem', color: 'var(--text-secondary)', marginTop: '8px', lineHeight: 1.45 }}>
                  {currentDiagnosis.preventive_plan}
                </p>
              </div>
            </div>
          ) : (
            <div style={{ textAlign: 'center', margin: 'auto', color: 'var(--text-muted)', padding: '40px 0' }}>
              <Plane size={36} style={{ color: 'var(--glass-border)', margin: '0 auto 12px' }} />
              <div>No scans ingested yet for this plot.</div>
              <div style={{ fontSize: '0.8rem', marginTop: '4px' }}>
                Add sample captures above or upload flyover photos to trigger analysis.
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Historical Scans Gallery */}
      <div className="glass-panel" style={{ padding: '24px' }}>
        <h3 style={{ fontSize: '1.1rem', fontWeight: 700, color: 'var(--text-primary)', marginBottom: '16px' }}>
          {t('flight_logs', 'Aerial Telemetry & Pathology Flight Logs')} ({scans.length})
        </h3>
        {scans.length > 0 ? (
          <div className="table-container">
            <table className="glass-table">
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>Detected Crop</th>
                  <th>GPS Coordinates</th>
                  <th>GPS Source</th>
                  <th>Diagnosis</th>
                  <th>Severity</th>
                  <th>Confidence</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {scans.map((s) => (
                  <tr key={s.id}>
                    <td>{new Date(s.captured_at).toLocaleString()}</td>
                    <td style={{ fontWeight: 600 }}>{s.detected_crop_name || '—'}</td>
                    <td className="font-mono">{s.latitude.toFixed(4)}°N, {s.longitude.toFixed(4)}°E</td>
                    <td>
                      <span className={`badge ${s.gps_source === 'EXIF' ? 'badge-success' : 'badge-info'}`} style={{ fontSize: '0.7rem' }}>
                        {s.gps_source === 'EXIF' ? 'Photo GPS' : 'Plot Location'}
                      </span>
                    </td>
                    <td style={{ fontWeight: 600 }}>{s.diagnosis?.disease_name || 'Processed'}</td>
                    <td>
                      {s.diagnosis && (
                        <span className={`badge badge-${s.diagnosis.severity.toLowerCase() === 'critical' ? 'critical' : s.diagnosis.severity.toLowerCase() === 'medium' ? 'warning' : 'success'}`}>
                          {s.diagnosis.severity}
                        </span>
                      )}
                    </td>
                    <td className="font-mono">{s.diagnosis?.confidence_score}%</td>
                    <td>
                      <button
                        onClick={() => {
                          if (s.diagnosis) setCurrentDiagnosis(s.diagnosis);
                          setCurrentScan(s);
                        }}
                        className="btn-secondary"
                        style={{ padding: '4px 10px', fontSize: '0.78rem' }}
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
            No recorded flights yet for this plot.
          </div>
        )}
      </div>
    </div>
  );
};
