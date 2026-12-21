import { Trash2, Play, Archive, Users, Camera, Mic, Database, Search, HelpCircle, FileSearch, Tags, RefreshCw, ScanFace, Activity, RotateCcw, Grid3X3, Folder, Shuffle, Share2, HardDrive, TerminalSquare, Settings } from 'lucide-react';
import { parsePageHash } from './appLogic.js';

export const commands = [
  ['workflow-full-library', 'Full Library', Play, 'Run the full resumable pipeline'],
  ['workflow-ingest-ai', 'Auto AI Ingest', Play, 'End-to-end ingest: organize, frames, faces, multi-tag, speech, similarity, semantic'],
  ['workflow-new-downloads', 'New Downloads', Play, 'Recommended: scan, analyze, classify, apply, refresh'],
  ['workflow-review-cleanup', 'Review Cleanup', Archive, 'Recommended: normalize, classify review, dedupe, refresh'],
  ['workflow-face-balanced', 'Rebuild Faces', Users, 'Recommended: full frames, face scan, balanced cluster, report, plan'],
  ['workflow-vision-plan', 'Scene Plan', Camera, 'Recommended: full frames, OpenCLIP labels, dry-run vision plan'],
  ['workflow-transcribe-sample', 'Speech Sample', Mic, 'Transcribe a small local video sample'],
  ['index-metadata', 'Rebuild Index', Database, 'Import organized files into the virtual media library'],
  ['metadata-backfill', 'Metadata Backfill', Database, 'Fill duration, dimensions, and resolution'],
  ['repair-thumbnails', 'Repair Thumbnails', Camera, 'Repair missing or corrupted thumbnail cache'],
  ['index-similarity', 'Similarity Index', Archive, 'Build duplicate and similarity groups'],
  ['index-semantic-text', 'Semantic Text', Search, 'Build text, tag, and subtitle vectors for smart search'],
  ['index-semantic-vision', 'Semantic Vision', Camera, 'Import visual vectors for similar image/video search'],
  ['index-semantic-all', 'Semantic All', Search, 'Refresh all smart search vectors'],
  ['diagnose-search', 'Search Diagnose', HelpCircle, 'Inspect search capability coverage'],
  ['transcribe-sample', 'Speech Sample', Mic, 'Transcribe up to 5 videos'],
  ['transcribe', 'Transcribe', Mic, 'Transcribe more videos'],
  ['scan', 'Scan', Search, 'Rebuild manifests and move plan'],
  ['analyze-filenames', 'Analyze Names', FileSearch, 'Mine actor and keyword signals'],
  ['classify-keywords', 'Keywords', Tags, 'Move clear Unknown items into keyword buckets'],
  ['normalize-organized', 'Normalize', Archive, 'Flatten actor folders and move weak actor names to review'],
  ['refresh-state', 'Refresh State', RefreshCw, 'Recount library state snapshot'],
  ['extract-frames-sample', 'Frames Sample', Camera, 'Cache frames for a small sample'],
  ['extract-frames-retry-failed', 'Retry Frames', Camera, 'Retry failed frame extraction rows'],
  ['face-setup', 'Face Setup', ScanFace, 'Show local face dependency status'],
  ['vision-scan-sample', 'Vision Sample', Camera, 'Run OpenCLIP sample when CLIP image is used'],
  ['vision-scan-strong', 'Vision Strong Rescan', Camera, 'Rescan low-confidence media with the strong model'],
  ['index-vision', 'Sync Vision', Camera, 'Import vision outputs into media tags and timelines'],
  ['retag-vision-multilabel', 'Multi-label Retag', Tags, 'Generate multi-dimensional tags from cached OpenCLIP vectors'],
  ['match-face-authors', 'Match Face Authors', ScanFace, 'Suggest author identities by comparing face prototypes'],
  ['vlm-tag-sample', 'VLM Open Tag Sample', Camera, 'Generate open-vocabulary tags using configured VLM API'],
  ['vlm-tag-batch', 'VLM Open Tag Batch', Camera, 'Generate open-vocabulary captions and tags for a batch of 100 items'],
  ['train-vision-calibrator', 'Train Calibrator', Tags, 'Train lightweight tag calibrators from manual feedback'],
  ['face-scan-sample', 'Face Sample', ScanFace, 'Detect faces for a small sample'],
  ['face-cluster', 'Cluster Faces', Users, 'Group similar local face embeddings'],
  ['face-cluster-balanced', 'Cluster Balanced', Users, 'Balanced same-face clustering'],
  ['face-cluster-relaxed', 'Cluster Relaxed', Users, 'Wider clustering for manual review'],
  ['face-cluster-report', 'Face Report', Activity, 'Summarize face groups for review'],
  ['apply-face-groups-dry-run', 'Face Plan', Play, 'Create face move plan only'],
  ['apply-face-groups', 'Apply Faces', Play, 'Move face-grouped files'],
  ['dedupe-organized-dry-run', 'Dedupe Plan', Archive, 'Find exact duplicate organized files'],
  ['dedupe-organized', 'Dedupe Apply', Archive, 'Move exact duplicates to review'],
  ['organize-review', 'Clean Review', Archive, 'Classify review, move non-media, exact dedupe'],
  ['apply-vision-labels-dry-run', 'Vision Plan', Camera, 'Create scene/category move plan only'],
  ['apply-vision-labels', 'Vision Apply', Camera, 'Move Unknown/Review by scene labels'],
  ['apply', 'Apply Plan', Play, 'Move files using move_plan.csv'],
  ['apply-include-review', 'Apply All', Play, 'Move all planned files including review items'],
  ['clean-empty-dirs', 'Clean Dirs', RotateCcw, 'Remove empty organization folders'],
];

export const navGroups = [
  ['navWorkspace', [
    ['dashboard', 'dashboard', Grid3X3],
    ['quickFind', 'quickFind', Search],
    ['library', 'library', Folder],
    ['randomFlow', 'randomFlow', Shuffle],
  ]],
  ['navOrganize', [
    ['authors', 'authors', Users],
    ['faces', 'faces', Users],
    ['tagGraph', 'tagGraph', Share2],
    ['recovery', 'recovery', Trash2],
  ]],
  ['navSystem', [
    ['models', 'models', HardDrive],
    ['diagnostics', 'diagnostics', HelpCircle],
    ['jobs', 'jobs', Activity],
    ['logs', 'logs', TerminalSquare],
    ['settings', 'settings', Settings],
  ]],
];

export const navPages = new Set(navGroups.flatMap(([, items]) => items.map(([id]) => id)));

export function pageFromLocation() {
  return parsePageHash(window.location.hash, navPages);
}

export const workflowSteps = {
  'workflow-new-downloads': ['scan', 'filename-analysis', 'keyword-classification', 'apply-move-plan', 'refresh-state', 'index-metadata'],
  'workflow-review-cleanup': ['normalize', 'keyword-classification', 'review-cleanup', 'refresh-state', 'index-metadata'],
  'workflow-face-balanced': ['extract-frames', 'face-scan', 'face-cluster', 'face-report', 'apply-face-groups'],
  'workflow-vision-plan': ['extract-frames', 'vision-scan', 'index-vision', 'apply-vision-labels'],
  'workflow-ingest-ai': ['scan', 'filename-analysis', 'keyword-classification', 'apply-move-plan', 'refresh-state', 'index-metadata', 'metadata-backfill', 'thumbnail-repair', 'extract-frames', 'face-scan', 'face-cluster', 'face-report', 'match-face-authors', 'vision-scan', 'index-vision', 'retag-vision-multilabel', 'transcribe', 'index-similarity', 'index-semantic'],
  'workflow-full-library': ['scan', 'filename-analysis', 'keyword-classification', 'apply-move-plan', 'normalize', 'review-cleanup', 'refresh-state', 'extract-frames', 'face-scan', 'face-cluster', 'face-report', 'apply-face-groups', 'vision-scan', 'index-vision', 'apply-vision-labels', 'dedupe', 'index-metadata', 'metadata-backfill', 'index-similarity', 'transcribe', 'thumbnail-repair', 'index-semantic', 'quality-gate'],
  'workflow-transcribe-sample': ['index-metadata', 'transcribe'],
  'model-pull-recommended': ['model-download', 'model-download', 'model-download', 'model-download', 'model-download', 'model-download'],
};
