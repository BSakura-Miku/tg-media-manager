import { visionCapabilities } from './appLogic.js';
import { HelpCircle, Download, Save, HardDrive, Trash2, FolderOpen, Folder, RefreshCw, LockKeyhole } from 'lucide-react';
import { prettyBytes } from './shared.jsx';
import React, { useState } from 'react';

export function FieldLabel({ label, help }) {
  return (
    <span className="fieldLabel">
      {label}
      {help && <HelpCircle className="fieldHelp" size={15} tabIndex="0" aria-label={help}><title>{help}</title></HelpCircle>}
    </span>
  );
}

export function CapabilityCenter({ catalog, start, busy, t }) {
  const models = catalog?.models || [];
  const byId = Object.fromEntries(models.map(model => [model.id, model]));
  const ready = id => byId[id]?.status === 'ready';
  const vision = visionCapabilities(catalog);
  const speechModel = ['sensevoice-small-gguf', 'faster-whisper-large-v3-turbo', 'faster-whisper-medium', 'faster-whisper-small', 'funasr-nano-onnx']
    .map(id => byId[id])
    .find(item => item?.status === 'ready' && Number(item?.bytes || 0) > 0) || byId['sensevoice-small-gguf'];
  const capabilityRows = [
    { id: 'filename', group: 'core', name: t.filename_analysis, status: 'ready', source: t.builtIn, purpose: t.capPurposeFilename, deleteable: false, action: 'analyze-filenames' },
    { id: 'thumbs', group: 'core', name: t.frameCache, status: 'ready', source: t.builtIn, purpose: t.capPurposeThumbs, deleteable: false, action: 'repair-thumbnails' },
    { id: 'metadata', group: 'core', name: t.metadataBackfill, status: 'ready', source: 'ffprobe / Pillow', purpose: t.capPurposeMetadata, deleteable: false, action: 'metadata-backfill' },
    { id: 'faces', group: 'downloadable', name: t.faces, status: ready('insightface-buffalo-l') ? 'ready' : 'missing', source: 'InsightFace / ArcFace', purpose: t.capPurposeFaces, model: byId['insightface-buffalo-l'], deleteable: true, action: 'workflow-face-balanced' },
    { id: 'vision', group: 'downloadable', name: t.visionPipeline, status: vision.vision, source: vision.source, purpose: t.capPurposeVision, model: vision.model, deleteable: true, action: 'index-semantic-vision' },
    { id: 'speech', group: 'downloadable', name: t.transcribeWorkflow, status: ready('sensevoice-small-gguf') || ready('funasr-nano-onnx') || ready('faster-whisper-large-v3-turbo') || ready('faster-whisper-small') || ready('faster-whisper-medium') ? 'ready' : 'missing', source: 'SenseVoice / Fun-ASR / Whisper', purpose: t.capPurposeSpeech, model: speechModel, deleteable: true, action: 'transcribe' },
    { id: 'subtitle', group: 'downloadable', name: t.subtitles, status: ready('faster-whisper-medium') || ready('faster-whisper-large-v3-turbo') || ready('faster-whisper-small') || ready('funasr-nano-onnx') || ready('sensevoice-small-gguf') ? 'ready' : 'missing', source: 'WebVTT generator', purpose: t.capPurposeSubtitle, deleteable: false, action: 'transcribe' },
    { id: 'vectors', group: 'downloadable', name: t.semanticVectors, status: vision.vectors, source: 'BGE + ' + vision.source, purpose: t.capPurposeVectors, model: byId['bge-small-text'], deleteable: true, action: 'index-semantic-all' },
    { id: 'vlm', group: 'downloadable', name: 'VLM', status: ready('vlm-lite') ? 'ready' : 'missing', source: 'Local VLM', purpose: t.capPurposeVlm, model: byId['vlm-lite'], deleteable: true, action: 'diagnose-search' },
  ];
  const label = status => ({ ready: t.capabilityReady, partial: t.capabilityPartial, missing: t.capabilityMissing }[status] || status);
  const renderGroup = (group, title) => (
    <div className="capabilityGroup">
      <h3>{title}</h3>
      <div className="capabilityGrid">
        {capabilityRows.filter(item => item.group === group).map(item => (
          <article className={`capabilityCard ${item.status}`} key={item.id}>
            <div className="capabilityTop"><strong>{item.name}</strong><span>{label(item.status)}</span></div>
            <p><b>{t.purpose}</b> {item.purpose}</p>
            <p><b>{t.source}</b> {item.source}</p>
            {item.id === 'vision' && vision.coverage && <p>{t.visualCoverage} {vision.coverage}</p>}
            <p><b>{t.modelSize}</b> {item.model ? prettyBytes(item.model.bytes) : t.builtIn} · {item.deleteable ? t.deleteable : t.notDeleteable}</p>
            {item.action && <button type="button" className="panelButton capabilityAction" disabled={busy} onClick={() => start(item.action)}>{t.runAction}: {t.commandNames?.[item.action] || item.action}</button>}
          </article>
        ))}
      </div>
    </div>
  );
  return (
    <section className="capabilityCenter">
      <div className="panelHead"><h2>{t.capabilityCenter}</h2><span>{catalog?.root || '/models'}</span></div>
      {renderGroup('core', t.coreCapabilities)}
      {renderGroup('downloadable', t.downloadableCapabilities)}
    </section>
  );
}

export function ModelsPanel({ catalog, drafts, setDrafts, manifestDraft, setManifestDraft, modelDraftDirtyRef, manifestDraftDirtyRef, saveModelSource, saveManifestSource, pullModel, deleteModel, start, busy, t }) {
  const models = catalog?.models || [];
  const statusLabel = {
    ready: t.modelReady,
    missing: t.modelMissing,
    needs_url: t.modelNeedsUrl,
  };
  const recommended = models.filter(model => model.recommended && model.status !== 'ready').length;
  function updateDraft(modelId, key, value) {
    modelDraftDirtyRef.current = true;
    setDrafts(current => ({ ...current, [modelId]: { ...(current[modelId] || {}), [key]: value } }));
  }
  function updateManifestDraft(value) {
    manifestDraftDirtyRef.current = true;
    setManifestDraft(value);
  }
  function modelPlaceholder(model) {
    if (model.id?.includes('onnx') || model.path?.endsWith('.onnx')) return 'https://github.com/.../model.onnx';
    if (model.path?.endsWith('.gguf')) return 'https://github.com/.../model.gguf';
    return 'https://github.com/.../model.bin';
  }
  function modelUrlSourceLabel(model) {
    if (model.url_source === 'default') return t.modelUrlSourceDefault;
    if (model.url_source === 'settings') return t.modelUrlSourceSettings;
    if (model.url_source === 'env') return t.modelUrlSourceEnv;
    return t.modelUrlSourceMissing;
  }
  return (
    <section className="panel modelPanel">
      <div className="panelHead">
        <div>
          <h2>{t.modelManager}</h2>
          <p>{t.modelHint}</p>
        </div>
        <div className="panelActions">
          <span>{t.modelRoot}: {catalog?.root || '/models'}</span>
          <button className="panelButton" disabled={busy || recommended === 0} onClick={() => start('model-pull-recommended')}><Download size={16} />{t.downloadRecommended}</button>
        </div>
      </div>
      <div className="hintBox smallHint">
        <span>{t.modelCatalogNote || (t.locale === 'zh-CN' ? '模型来源可在下方各模型卡片中单独配置和校验（SHA256）。' : 'Configure and verify (SHA256) individual model sources in the cards below.')}</span>
      </div>
      <CapabilityCenter catalog={catalog} start={start} busy={busy} t={t} />
      {busy && <div className="hintBox smallHint"><span>{t.modelBusyHint}</span></div>}
      <div className="modelGrid">
        {models.map(model => {
          const draft = drafts?.[model.id] || { url: model.source_url || '', sha256: model.sha256 || '' };
          const description = t.locale === 'zh-CN' ? (model.description_zh || model.description) : model.description;
          return (
          <article className={`modelCard ${model.status}`} key={model.id}>
            <div className="modelCardTop">
              <HardDrive size={20} />
              <div>
                <strong>{model.name}</strong>
                <span>{model.category} · {model.kind === 'file' ? t.modelFile : t.modelRuntimeCache}</span>
              </div>
              <b>{statusLabel[model.status] || model.status}</b>
            </div>
            <p>{description}</p>
            <div className="modelMeta">
              <div><span>{t.modelSize}</span><strong>{prettyBytes(model.bytes)}</strong>{model.size_note && <small>{model.size_note}</small>}</div>
              <div><span>{t.modelPath}</span><strong title={model.path}>{model.path}</strong></div>
              {model.url_env && <div><span>URL env</span><strong>{model.url_env}{model.url_configured ? '' : ' unset'}</strong></div>}
              {model.official_url && <div><span>{t.modelOfficialRef}</span><a href={model.official_url} target="_blank" rel="noreferrer">{model.official_url}</a></div>}
            </div>
            {model.source_editable && (
              <div className="modelSourceForm">
                <label>{t.modelSourceUrl}<input value={draft.url || ''} onChange={event => updateDraft(model.id, 'url', event.target.value)} placeholder={modelPlaceholder(model)} /><small>{modelUrlSourceLabel(model)}</small></label>
                <label>{t.modelSha256}<input value={draft.sha256 || ''} onChange={event => updateDraft(model.id, 'sha256', event.target.value)} placeholder="optional 64-char checksum" /></label>
                <button className="panelButton" onClick={() => saveModelSource(model.id, draft)}><Save size={16} />{t.saveModelSource}</button>
              </div>
            )}
            <div className="modelActions">
              <button className="panelButton" disabled={busy || model.status === 'needs_url'} onClick={() => pullModel(model.id)}><Download size={16} />{t.downloadModel}</button>
              <button className="panelButton dangerButton" disabled={!model.present || busy} onClick={() => deleteModel(model.id)}><Trash2 size={16} />{t.deleteModel}</button>
            </div>
          </article>
        );
        })}
      </div>
    </section>
  );
}

export function SettingsPanel({ settings, setSettings, saveSettings, changePassword, browse, directories, browsePath, setBrowsePath, monitor, checkMonitorNow, t }) {
  const [passwords, setPasswords] = useState({ current: '', next: '', confirm: '' });
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [passwordError, setPasswordError] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const cfg = settings || {
    media_root: '/media',
    output_root: '/media',
    source_dirs: '',
    language: 'zh-CN',
    compute_device: 'auto',
    ffmpeg_hwaccel: 'auto',
    openvino_device: 'GPU',
    openclip_model: 'ViT-L-16-SigLIP2-256',
    openclip_pretrained: 'webli',
    openclip_strong_model: 'ViT-SO400M-14-SigLIP2-378',
    openclip_strong_pretrained: 'webli',
    openclip_strong_threshold: 0.62,
    openclip_strong_low_conf_only: true,
    vision_multitag_threshold: 0.24,
    vision_multitag_max: 8,
    bge_subtitle_autotag: true,
    face_author_threshold: 0.68,
    enable_perceptual_hash: true,
    similarity_visual_threshold: 0.96,
    similarity_keep_strategy: 'quality',
    face_providers: 'OpenVINOExecutionProvider,CPUExecutionProvider',
    whisper_device: 'cpu',
    whisper_model: 'medium',
    whisper_compute_type: 'int8',
    whisper_beam_size: 5,
    whisper_language: '',
    whisper_initial_prompt: '',
    asr_engine: 'auto',
    transcript_engine: 'auto',
    subtitle_max_chars: 24,
    subtitle_max_seconds: 7,
    subtitle_min_seconds: 0.8,
    subtitle_max_gap: 0.8,
    audio_tag_mode: 'sensevoice-sample',
    audio_tag_sample_seconds: 30,
    sensevoice_gguf_bin: 'llama-sensevoice',
    sensevoice_gguf_model: '/models/sensevoice/SenseVoiceSmall.gguf',
    sensevoice_gguf_command: '',
    frame_workers: 1,
    frames_per_video: 3,
    frame_checkpoint_every: 100,
    transcribe_max_seconds: 0,
    monitor_enabled: false,
    monitor_dirs: '',
    monitor_interval_minutes: 10,
    monitor_workflow: 'workflow-new-downloads',
    vlm_api_url: '',
    vlm_translate_queries: false,
    vlm_model: '',
    browse_roots: ['/media'],
  };
  function update(key, value) {
    setSettings({ ...cfg, [key]: value });
  }
  return (
    <section className="twoCol settingsLayout">
      <div className="panel">
        <div className="panelHead"><h2>{t.settings}</h2><span>{cfg.language}</span></div>
        <div className="formGrid">
          <label>{t.mediaRoot}<input value={cfg.media_root || ''} onChange={event => update('media_root', event.target.value)} /></label>
          <label>{t.outputRoot}<input value={cfg.output_root || ''} onChange={event => update('output_root', event.target.value)} /></label>
          <label>{t.sourceDirs}<input value={cfg.source_dirs || ''} onChange={event => update('source_dirs', event.target.value)} placeholder="photos,photos2,videos,videos2" /><small>{t.sourceDirsHint}</small></label>
          <button type="button" className="settingsModeButton" aria-expanded={showAdvanced} onClick={() => setShowAdvanced(value => !value)}>{showAdvanced ? t.hideAdvancedSettings : t.advancedSettings}</button>
          <div className={`advancedSettingsFields ${showAdvanced ? 'open' : ''}`} hidden={!showAdvanced}>
          <div className="formSectionTitle">{t.hardware}</div>
          <label><FieldLabel label={t.computeDevice} help={t.settingHelp?.computeDevice} /><select value={cfg.compute_device || 'auto'} onChange={event => update('compute_device', event.target.value)}><option value="auto">{t.auto}</option><option value="gpu">{t.gpuPreferred}</option><option value="cpu">{t.cpuOnly}</option></select><small>{t.gpuHint}</small></label>
          <label><FieldLabel label={t.ffmpegHwaccel} help={t.settingHelp?.ffmpegHwaccel} /><select value={cfg.ffmpeg_hwaccel || 'auto'} onChange={event => update('ffmpeg_hwaccel', event.target.value)}><option value="auto">{t.auto}</option><option value="vaapi">VAAPI</option><option value="qsv">Intel QSV</option><option value="none">{t.ffmpegNone}</option></select></label>
          <label><FieldLabel label="Frame workers" help={t.settingHelp?.frameWorkers} /><input type="number" min="1" max="16" value={cfg.frame_workers || 1} onChange={event => update('frame_workers', event.target.value)} /><small>NAS 建议 3-4；太高会打满磁盘 IO。</small></label>
          <label><FieldLabel label="Frames per video" help={t.settingHelp?.framesPerVideo} /><input type="number" min="1" max="12" value={cfg.frames_per_video || 3} onChange={event => update('frames_per_video', event.target.value)} /></label>
          <label><FieldLabel label="Checkpoint every" help={t.settingHelp?.checkpointEvery} /><input type="number" min="10" max="1000" value={cfg.frame_checkpoint_every || 100} onChange={event => update('frame_checkpoint_every', event.target.value)} /><small>抽帧索引和任务进度的落盘频率。</small></label>
          <label><FieldLabel label={t.openvinoDevice} help={t.settingHelp?.openvinoDevice} /><select value={cfg.openvino_device || 'GPU'} onChange={event => update('openvino_device', event.target.value)}><option value="GPU">{t.gpu}</option><option value="CPU">{t.cpu}</option><option value="AUTO">{t.openvinoAuto}</option></select></label>
          <label><FieldLabel label={t.openclipModel} help={t.settingHelp?.openclipModel} /><input value={cfg.openclip_model || 'ViT-L-16-SigLIP2-256'} onChange={event => update('openclip_model', event.target.value)} placeholder="ViT-L-16-SigLIP2-256" /><small>{t.openclipHint}</small></label>
          <label><FieldLabel label={t.openclipPretrained} help={t.settingHelp?.openclipPretrained} /><input value={cfg.openclip_pretrained || 'webli'} onChange={event => update('openclip_pretrained', event.target.value)} placeholder="webli" /></label>
          <label><FieldLabel label={t.openclipStrongModel} help={t.settingHelp?.openclipModel} /><input value={cfg.openclip_strong_model || 'ViT-SO400M-14-SigLIP2-378'} onChange={event => update('openclip_strong_model', event.target.value)} placeholder="ViT-SO400M-14-SigLIP2-378" /></label>
          <label><FieldLabel label={t.openclipStrongPretrained} help={t.settingHelp?.openclipPretrained} /><input value={cfg.openclip_strong_pretrained || 'webli'} onChange={event => update('openclip_strong_pretrained', event.target.value)} placeholder="webli" /></label>
          <label><FieldLabel label={t.openclipStrongThreshold} help={t.settingHelp?.openclipStrongThreshold} /><input type="number" min="0.01" max="0.99" step="0.01" value={cfg.openclip_strong_threshold ?? 0.62} onChange={event => update('openclip_strong_threshold', event.target.value)} /></label>
          <label className="checkLine"><input type="checkbox" checked={cfg.openclip_strong_low_conf_only !== false} onChange={event => update('openclip_strong_low_conf_only', event.target.checked)} />{t.openclipStrongLowOnly}</label>
          <label><FieldLabel label={t.visionMultitagThreshold} /><input type="number" min="0.10" max="0.80" step="0.01" value={cfg.vision_multitag_threshold ?? 0.24} onChange={event => update('vision_multitag_threshold', event.target.value)} /></label>
          <label><FieldLabel label={t.visionMultitagMax} /><input type="number" min="2" max="20" step="1" value={cfg.vision_multitag_max ?? 8} onChange={event => update('vision_multitag_max', event.target.value)} /></label>
          <label><FieldLabel label={t.faceAuthorThreshold} /><input type="number" min="0.40" max="0.95" step="0.01" value={cfg.face_author_threshold ?? 0.68} onChange={event => update('face_author_threshold', event.target.value)} /></label>
          <label className="checkLine"><input type="checkbox" checked={cfg.enable_perceptual_hash !== false} onChange={event => update('enable_perceptual_hash', event.target.checked)} />{t.enablePerceptualHash}</label>
          <label><FieldLabel label={t.similarityVisualThreshold} /><input type="number" min="0.85" max="0.99" step="0.01" value={cfg.similarity_visual_threshold ?? 0.96} onChange={event => update('similarity_visual_threshold', event.target.value)} /></label>
          <label><FieldLabel label={t.similarityKeepStrategy} /><select value={cfg.similarity_keep_strategy || 'quality'} onChange={event => update('similarity_keep_strategy', event.target.value)}><option value="quality">{t.similarityKeepQuality}</option><option value="size">{t.similarityKeepSize}</option></select></label>
          <label><FieldLabel label={t.vlmApiUrl} /><input value={cfg.vlm_api_url || ''} onChange={event => update('vlm_api_url', event.target.value)} placeholder="http://127.0.0.1:11434/v1" /><small>{t.vlmHint}</small></label>
          <label className="checkLine"><input type="checkbox" checked={!!cfg.vlm_translate_queries} onChange={event => update('vlm_translate_queries', event.target.checked)} />{t.translateQueries}</label>
          <label><FieldLabel label={t.vlmModel} /><input value={cfg.vlm_model || ''} onChange={event => update('vlm_model', event.target.value)} placeholder="qwen2.5-vl" /></label>
          <label><FieldLabel label={t.faceProviders} help={t.settingHelp?.faceProviders} /><select value={cfg.face_providers || 'OpenVINOExecutionProvider,CPUExecutionProvider'} onChange={event => update('face_providers', event.target.value)}><option value="OpenVINOExecutionProvider,CPUExecutionProvider">OpenVINO + CPU fallback</option><option value="CPUExecutionProvider">CPUExecutionProvider</option></select></label>
          <label><FieldLabel label={t.transcriptEngine} help={t.settingHelp?.transcriptEngine} /><select value={cfg.transcript_engine || cfg.asr_engine || 'auto'} onChange={event => update('transcript_engine', event.target.value)}><option value="stable-faster-whisper">{t.asrStableWhisper}</option><option value="auto">{t.transcriptAuto}</option><option value="funasr-nano-onnx">{t.asrFunAsrNano}</option><option value="sensevoice-gguf">{t.asrSenseVoice}</option><option value="faster-whisper">{t.asrWhisper}</option></select></label>
          <label><FieldLabel label={t.audioTagMode} help={t.settingHelp?.audioTagMode} /><select value={cfg.audio_tag_mode || 'sensevoice-sample'} onChange={event => update('audio_tag_mode', event.target.value)}><option value="sensevoice-sample">{t.audioTagSenseVoiceSample}</option><option value="sensevoice-multipoint">{t.audioTagSenseVoiceMultipoint}</option><option value="sensevoice-full">{t.audioTagSenseVoiceFull}</option><option value="off">{t.audioTagOff}</option></select></label>
          <label className="checkLine"><input type="checkbox" checked={cfg.bge_subtitle_autotag !== false} onChange={event => update('bge_subtitle_autotag', event.target.checked)} />{t.bgeSubtitleAutotag}</label>
          <label><FieldLabel label={t.audioTagSampleSeconds} help={t.settingHelp?.audioTagSampleSeconds} /><input type="number" min="0" max="3600" value={cfg.audio_tag_sample_seconds ?? 30} onChange={event => update('audio_tag_sample_seconds', event.target.value)} /></label>
          <label><FieldLabel label={t.asrEngine} help={t.settingHelp?.asrEngine} /><select value={cfg.asr_engine || 'auto'} onChange={event => update('asr_engine', event.target.value)}><option value="auto">{t.asrAuto}</option><option value="sensevoice-gguf">{t.asrSenseVoice}</option><option value="faster-whisper">{t.asrWhisper}</option></select></label>
          <label>{t.senseVoiceModel}<input value={cfg.sensevoice_gguf_model || '/models/sensevoice/SenseVoiceSmall.gguf'} onChange={event => update('sensevoice_gguf_model', event.target.value)} /></label>
          <label>{t.senseVoiceBin}<input value={cfg.sensevoice_gguf_bin || 'llama-sensevoice'} onChange={event => update('sensevoice_gguf_bin', event.target.value)} /></label>
          <label>{t.senseVoiceCommand}<input value={cfg.sensevoice_gguf_command || ''} onChange={event => update('sensevoice_gguf_command', event.target.value)} placeholder="{bin} -m {model} -f {audio} --language auto" /><small>{t.senseVoiceCommandHint}</small></label>
          <label><FieldLabel label={t.whisperDevice} help={t.settingHelp?.whisperDevice} /><select value={cfg.whisper_device || 'cpu'} onChange={event => update('whisper_device', event.target.value)}><option value="cpu">{t.cpu}</option><option value="cuda">CUDA</option></select></label>
          <label>{t.whisperModel}<select value={cfg.whisper_model || 'medium'} onChange={event => update('whisper_model', event.target.value)}><option value="small">small</option><option value="medium">medium</option><option value="large-v3-turbo">large-v3-turbo</option><option value="large-v3">large-v3</option><option value="base">base</option></select></label>
          <label>{t.whisperComputeType}<select value={cfg.whisper_compute_type || 'int8'} onChange={event => update('whisper_compute_type', event.target.value)}><option value="int8">int8</option><option value="int8_float16">int8_float16</option><option value="float16">float16</option><option value="float32">float32</option></select></label>
          <label>{t.whisperBeamSize}<input type="number" min="1" max="10" value={cfg.whisper_beam_size ?? 5} onChange={event => update('whisper_beam_size', event.target.value)} /></label>
          <label>{t.whisperLanguage}<input value={cfg.whisper_language || ''} onChange={event => update('whisper_language', event.target.value)} placeholder="auto / zh / ja / en" /></label>
          <label>{t.whisperPrompt}<input value={cfg.whisper_initial_prompt || ''} onChange={event => update('whisper_initial_prompt', event.target.value)} placeholder="人名、频道名、常见专有词" /></label>
          <label>{t.subtitleMaxChars}<input type="number" min="8" max="80" value={cfg.subtitle_max_chars ?? 24} onChange={event => update('subtitle_max_chars', event.target.value)} /></label>
          <label>{t.subtitleMaxSeconds}<input type="number" min="1" max="20" step="0.5" value={cfg.subtitle_max_seconds ?? 7} onChange={event => update('subtitle_max_seconds', event.target.value)} /></label>
          <label>{t.subtitleMinSeconds}<input type="number" min="0.4" max="4" step="0.1" value={cfg.subtitle_min_seconds ?? 0.8} onChange={event => update('subtitle_min_seconds', event.target.value)} /></label>
          <label>{t.subtitleMaxGap}<input type="number" min="0.1" max="5" step="0.1" value={cfg.subtitle_max_gap ?? 0.8} onChange={event => update('subtitle_max_gap', event.target.value)} /></label>
          <label><FieldLabel label={t.transcribeMaxSeconds} help={t.settingHelp?.transcribeMaxSeconds} /><input type="number" min="0" max="86400" value={cfg.transcribe_max_seconds ?? 0} onChange={event => update('transcribe_max_seconds', event.target.value)} /><small>{t.transcribeFullHint}</small></label>
          </div>
          <div className="formSectionTitle">{t.monitor}</div>
          <label className="checkLine"><input type="checkbox" checked={!!cfg.monitor_enabled} onChange={event => update('monitor_enabled', event.target.checked)} />{t.monitorEnabled}</label>
          <label>{t.monitorDirs}<input value={cfg.monitor_dirs || ''} onChange={event => update('monitor_dirs', event.target.value)} placeholder={cfg.source_dirs || 'photos,photos2,videos,videos2'} /><small>{t.monitorDirsHint}</small></label>
          <label>{t.monitorInterval}<input type="number" min="1" max="1440" value={cfg.monitor_interval_minutes || 10} onChange={event => update('monitor_interval_minutes', event.target.value)} /></label>
          <label>{t.monitorWorkflow}<select value={cfg.monitor_workflow || 'workflow-new-downloads'} onChange={event => update('monitor_workflow', event.target.value)}><option value="workflow-new-downloads">{t.commandNames?.['workflow-new-downloads'] || 'workflow-new-downloads'}</option><option value="workflow-ingest-ai">{t.commandNames?.['workflow-ingest-ai'] || 'workflow-ingest-ai'}</option></select></label>
          <label>{t.language}<select value={cfg.language || 'zh-CN'} onChange={event => update('language', event.target.value)}><option value="zh-CN">简体中文</option><option value="en">English</option></select></label>
          <button onClick={() => saveSettings(cfg)}><Save size={16} />{t.saveSettings}</button>
        </div>
      </div>
      <div className="panel">
        <div className="panelHead"><h2>{t.directories}</h2><span>{browsePath}</span></div>
        <form className="browseBar" onSubmit={event => { event.preventDefault(); browse(browsePath); }}>
          <input value={browsePath} onChange={event => setBrowsePath(event.target.value)} aria-label={t.currentPath} />
          <button type="submit"><FolderOpen size={16} />{t.browse}</button>
        </form>
        <div className="dirList">{(cfg.browse_roots || []).map(path => <button key={path} onClick={() => browse(path)}>{path}</button>)}{directories.map(dir => <button key={dir.path} onClick={() => browse(dir.path)}><Folder size={15} />{dir.name}</button>)}</div>
      </div>
      <div className="panel">
        <div className="panelHead"><h2>{t.monitorStatus}</h2><span>{monitor?.enabled ? 'on' : 'off'}</span></div>
        <div className="list">
          <div className="row"><span>{t.monitorDirs}</span><strong>{(monitor?.dirs || []).join(', ') || '-'}</strong></div>
          <div className="row"><span>{t.monitorInterval}</span><strong>{monitor?.interval_minutes || cfg.monitor_interval_minutes || 10}</strong></div>
          <div className="row"><span>last check</span><strong>{monitor?.last_checked_at || '-'}</strong></div>
          <div className="row"><span>last job</span><strong>{monitor?.last_job_id || '-'}</strong></div>
        </div>
        <button className="panelButton" onClick={checkMonitorNow}><RefreshCw size={16} />{t.checkNow}</button>
      </div>
      <div className="panel">
        <div className="panelHead"><h2>{t.privacyTitle}</h2><span>{t.localOnly}</span></div>
        <div className="hintBox"><span>{t.privacyCopy}</span></div>
        <div className="list">
          <div className="row"><span>APP_PASSWORD</span><strong>{t.password}</strong></div>
          <div className="row"><span>Risk queue</span><strong>_QUARANTINE / review</strong></div>
          <div className="row"><span>Audit log</span><strong>jobs + media_operations</strong></div>
        </div>
      </div>
      <div className="panel">
        <div className="panelHead"><h2>{t.security}</h2><span>{t.password}</span></div>
        <form className="formGrid" onSubmit={async event => {
          event.preventDefault();
          setPasswordError('');
          if (passwords.next !== passwords.confirm) { setPasswordError(t.passwordMismatch); return; }
          setPasswordBusy(true);
          try {
            await changePassword(passwords.current, passwords.next);
            setPasswords({ current: '', next: '', confirm: '' });
          } catch (exc) { setPasswordError(exc.message); }
          finally { setPasswordBusy(false); }
        }}>
          <label>{t.currentPassword}<input type="password" autoComplete="current-password" value={passwords.current} onChange={event => setPasswords({ ...passwords, current: event.target.value })} /></label>
          <label>{t.newPassword}<input type="password" minLength="10" autoComplete="new-password" value={passwords.next} onChange={event => setPasswords({ ...passwords, next: event.target.value })} /></label>
          <label>{t.confirmPassword}<input type="password" minLength="10" autoComplete="new-password" value={passwords.confirm} onChange={event => setPasswords({ ...passwords, confirm: event.target.value })} /></label>
          <small>{t.passwordHint}</small>
          {passwordError && <div className="alert" role="alert">{passwordError}</div>}
          <button type="submit" disabled={passwordBusy || !passwords.current || passwords.next.length < 10}><LockKeyhole size={16} />{passwordBusy ? t.loading : t.changePassword}</button>
        </form>
      </div>
    </section>
  );
}
