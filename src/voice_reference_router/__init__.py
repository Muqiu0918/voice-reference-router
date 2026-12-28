"""Audio reference inspector and router. No bundled speech weights."""
from .core import build_index, choose, interjections, review_index, scan_pcm
from .retry import RenderRequest, render_with_retry
from .universal import (EngineSpec, UniversalRequest, compile_dictionary, plan_engine,
                        render_universal, audit_wav, elevenlabs_payload, cosyvoice_arguments)
from .acoustic_emotion import emotion2vec_scores, annotate_dictionary, acoustic_preview
from .calibration import sensevoice_tag, text_scope, build_calibration, reconcile_attitude, calibrated_reference_preview, suggest_scope_revisions

from .direct_catalog import direct_reference_preview
from .onset_review import reconcile_onset_review

from .priority import make_priority_target, priority_reference_preview, priority_output_review
from .evidence import map_legacy_observation
