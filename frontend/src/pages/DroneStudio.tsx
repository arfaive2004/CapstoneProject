import React, { useEffect, useState } from 'react';
import { api } from '../services/api';
import type { DiseaseDiagnosis, DroneFlight, DroneScan, FarmPlot } from '../services/types';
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

  const loadPlotScans = async (plotId: string) => {
    try {
      const scanList = await api.getPlotScans(plotId);
      setScans(scanList);
      if (scanList.length > 0 && scanList[0].diagnosis) {
        setCurrentDiagnosis(scanList[0].diagnosis);
        setCurrentScan(scanList[0]);
      } else {
        setCurrentDiagnosis(null);
        setCurrentScan(null);
      }
    } catch (err) {
      console.error(err);
    }
  };

  const handleSelectPlot = (plotId: string) => {
    setSelectedPlotId(plotId);
    setBatchSummaryText(null);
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

  // Generates an in-memory sample capture and adds it to the batch, so
  // reviewers without a real drone can still try a multi-image flyover.
  const handleAddSample = (sampleType: 'blight' | 'mildew' | 'healthy') => {
    const canvas = document.createElement('canvas');
    canvas.width = 300;
    canvas.height = 300;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    // Base canopy: scattered green leaf-like blobs over a soil background,
    // not a flat color fill, so the same shape-based crop identification
    // the backend vision pipeline uses has real leaf structure to read.
    ctx.fillStyle = '#5a4632';
    ctx.fillRect(0, 0, 300, 300);
    for (let i = 0; i < 55; i++) {
      const cx = 15 + Math.random() * 270;
      const cy = 15 + Math.random() * 270;
      const isLesion =
        sampleType === 'blight' ? Math.random() < 0.5 :
        sampleType === 'mildew' ? Math.random() < 0.22 : Math.random() < 0.02;
      ctx.fillStyle = isLesion ? '#5b3a1e' : '#2e7d32';
      ctx.beginPath();
      ctx.ellipse(cx, cy, 14 + Math.random() * 6, 9 + Math.random() * 5, Math.random() * Math.PI, 0, Math.PI * 2);
      ctx.fill();
    }

    canvas.toBlob((blob) => {
      if (blob) {
        const file = new File([blob], `sample_${sampleType}_${Date.now()}.jpg`, { type: 'image/jpeg' });
        setPendingFiles((prev) => [...prev, file]);
      }
    }, 'image/jpeg');
  };

  const handleRunBatchInference = async () => {
    if (!selectedPlotId) {
      alert('Please select a plot first.');
      return;
    }
    if (pendingFiles.length === 0) {
      alert('Add at least one photo from the flyover, or load a sample capture.');
      return;
    }

    setIsScanning(true);
    setBatchSummaryText(null);
    try {
      const formData = new FormData();
      formData.append('plot_id', selectedPlotId);
      formData.append('altitude_m', altitude.toString());
      if (activeFlight) {
        formData.append('flight_session_id', activeFlight.id);
      }
      pendingFiles.forEach((file) => formData.append('images', file));

      const result = await api.ingestBatch(formData);

      const successfulResults = result.results.filter((r) => r.diagnosis);
      if (successfulResults.length > 0) {
        const worst = successfulResults.reduce((acc, r) => {
          const rank = (s?: string) => (s === 'CRITICAL' ? 3 : s === 'MEDIUM' ? 2 : 1);
          return rank(r.diagnosis?.severity) > rank(acc.diagnosis?.severity) ? r : acc;
        }, successfulResults[0]);
        if (worst.diagnosis) setCurrentDiagnosis(worst.diagnosis);
        if (worst.scan) setCurrentScan(worst.scan);
      }

      const { summary } = result;
      setBatchSummaryText(
        `${summary.successful}/${summary.total_images} images processed` +
        (summary.dominant_crop ? ` • detected: ${summary.dominant_crop}` : '') +
        (summary.most_severe ? ` • most severe: ${summary.most_severe}` : '')
      );

      setPendingFiles([]);
      await loadPlotScans(selectedPlotId);
    } catch (err: any) {
      alert(`Batch ingestion failed: ${err.message}`);
    } finally {
      setIsScanning(false);
    }
  };

  const selectedPlot = plots.find((p) => p.id === selectedPlotId);

  return (
    <div className="page-content">
      {/* Studio Header & Flight Status */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
        <div>
          <h1 style={{ fontSize: '1.85rem', fontWeight: 800, color: 'var(--text-primary)', letterSpacing: '-0.02em' }}>
            {t('drone_title', 'Autonomous Drone Studio & Field Vision AI')}
          </h1>
          <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem', marginTop: '4px' }}>
            {t('drone_desc', 'Upload a whole field flyover at once — crop identification, growth stage, and disease severity are all detected automatically, per photo.')}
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

          {/* Preloaded Sample Selector -- adds to the batch, doesn't replace it */}
          <div>
            <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '8px' }}>
              {t('load_samples', 'Add sample captures to this flyover batch:')}
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '8px' }}>
              <button type="button" onClick={() => handleAddSample('blight')} className="btn-secondary" style={{ fontSize: '0.78rem', padding: '8px' }}>
                {t('sample_blight', 'Foliar Blight')}
              </button>
              <button type="button" onClick={() => handleAddSample('mildew')} className="btn-secondary" style={{ fontSize: '0.78rem', padding: '8px' }}>
                {t('sample_mildew', 'Powdery Mildew')}
              </button>
              <button type="button" onClick={() => handleAddSample('healthy')} className="btn-secondary" style={{ fontSize: '0.78rem', padding: '8px' }}>
                {t('sample_healthy', 'Healthy Canopy')}
              </button>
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
              {t('upload_sub', 'JPEG, PNG • GPS read from each photo automatically')}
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
            <span>{isScanning ? t('analyzing_btn', 'Analyzing flyover batch with AI...') : t('analyze_btn', `Analyze Flyover Batch (${pendingFiles.length})`)}</span>
          </button>

          {batchSummaryText && (
            <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', textAlign: 'center' }}>
              {batchSummaryText}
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
              {/* Auto-detected crop & growth stage */}
              {currentScan && (
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
                  <div style={{ flex: 1, minWidth: '140px', background: 'rgba(255,255,255,0.03)', border: '1px solid var(--glass-border)', borderRadius: 'var(--radius-sm)', padding: '12px' }}>
                    <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Detected Crop</div>
                    <div style={{ fontSize: '1rem', fontWeight: 700, color: 'var(--text-primary)' }}>
                      {currentScan.detected_crop_name || 'Unidentified'}
                    </div>
                    <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                      {currentScan.detected_crop_confidence?.toFixed(0)}% confidence
                      {currentScan.crop_id ? ' • linked to your registered crop' : ' • not matched to a registered crop'}
                    </div>
                  </div>
                  <div style={{ flex: 1, minWidth: '140px', background: 'rgba(255,255,255,0.03)', border: '1px solid var(--glass-border)', borderRadius: 'var(--radius-sm)', padding: '12px' }}>
                    <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Growth Stage (visual estimate)</div>
                    <div style={{ fontSize: '0.95rem', fontWeight: 700, color: 'var(--text-primary)' }}>
                      {currentDiagnosis.estimated_growth_stage || '—'}
                    </div>
                    {currentDiagnosis.growth_stage_confidence != null && (
                      <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                        {currentDiagnosis.growth_stage_confidence.toFixed(0)}% confidence
                      </div>
                    )}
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
                  Identified Condition / Pathogen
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
                  Canopy Sector: <span style={{ color: 'var(--wheat-gold)' }}>{currentDiagnosis.affected_quadrant}</span>
                </div>
              </div>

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
