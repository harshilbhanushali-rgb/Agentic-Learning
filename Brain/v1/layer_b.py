from __future__ import annotations
import os
import numpy as np
import psycopg
import spacy
from config import Config
from preprocessing.transcript_parser import Turn, SpeakerRole
from preprocessing import embedder
from shared import storage
from shared import pinecone_store
from shared.scenario_vectors import build_scenario_vecs as _build_scenario_vecs
from shared.scenario_vectors import build_primary_topic_vecs as _build_primary_topic_vecs
from shared.tuning import load_tuning
from shared import trigger_quality as tq
# The relative top-K rule now lives in shared/ so ego_trap and the calibration
# harnesses can apply it without importing v1/. Re-imported under the old private
# names because callers outside this module reach for them directly
# (calibration/compare_matching_subset.py does `from v1.layer_b import _topk_pick`).
from shared.relative_match import flat_pick as _flat_pick
from shared.relative_match import is_sink_flags
from shared.relative_match import topk_pick as _topk_pick

_MIN_CONTENT_WORDS = 5

_nlp = spacy.load("en_core_web_lg", disable=["parser", "ner"])


def _is_substantive(text: str) -> bool:
    """Return False if text has fewer than _MIN_CONTENT_WORDS non-stop, alphabetic tokens."""
    doc = _nlp(text)
    content = [t for t in doc if t.is_alpha and not t.is_stop]
    return len(content) >= _MIN_CONTENT_WORDS


# BACKCHANNEL BRIDGING -- an experiment, OFF unless BRAIN_BRIDGE_BACKCHANNELS=1 (set only by
# ops/rebuild_bridge.py, which builds a separate test Brain). Without it, a client "Yeah." in
# the middle of Naren's reply ends the reply, and what he says after it lands in no pair --
# often the reason behind the advice (ask-naren/golden/README.md, "the Layer B gap").
# A backchannel is a short client line that is not a question: "Yeah.", "Okay, got it."
_BACKCHANNEL_MAX_WORDS = 3


def _bridge_backchannels() -> bool:
    return os.environ.get("BRAIN_BRIDGE_BACKCHANNELS") == "1"


def _is_backchannel(text: str) -> bool:
    words = text.split()
    return 0 < len(words) <= _BACKCHANNEL_MAX_WORDS and "?" not in text


def extract_pairs(
    turns: list[Turn],
    db_call_id: int,
) -> list[dict]:
    bridge = _bridge_backchannels()
    pairs = []
    i = 0
    while i < len(turns):
        turn = turns[i]
        if turn.role != SpeakerRole.CLIENT:
            i += 1
            continue
        if not _is_substantive(turn.text):
            i += 1
            continue
        trigger_turn = turn
        response_parts = []
        j = i + 1
        while j < len(turns):
            t = turns[j]
            if t.role == SpeakerRole.NAREN:
                if _is_substantive(t.text):
                    response_parts.append(t.text)
                j += 1
            elif t.role == SpeakerRole.JOVEO_OTHER:
                j += 1
            elif bridge and _is_backchannel(t.text):
                j += 1
            else:
                break
        if response_parts:
            pairs.append({
                "call_id": db_call_id,
                "scenario_id": None,
                "scenario_key": None,
                "turn_index": trigger_turn.index,
                "trigger_text": trigger_turn.text,
                "response_text": " ".join(response_parts),
            })
        i = j if response_parts else i + 1
    return pairs


def assign_scenarios(
    pairs: list[dict],
    scenario_map: dict[str, dict],
    config: Config,
) -> list[list[float]]:
    """Assign each pair to its best-matching scenarios by RELATIVE similarity.

    The old rule was an absolute cosine floor of 0.30 against every scenario. That
    does not scale with taxonomy size: at 149 scenarios, 70% of pairs cleared it
    against nearly all of them at once, which left Layer C training on a
    near-random response pool. An absolute threshold also has no defensible value
    -- these embeddings put short conversational text in a narrow similarity band,
    so the number that works at one corpus size is wrong at the next.

    Relative top-K is scale-invariant instead: rank scenarios per trigger, keep
    those within RELATIVE_MARGIN of the trigger's OWN best match, cap the count.
    A trigger that genuinely fits one scenario keeps one; an ambiguous trigger
    keeps a few; nothing keeps 149.

    Sinks (is_coachable=false clusters -- mechanics, pleasantries) stay match
    candidates on purpose. If a junk trigger's best match is a sink, it is filed
    there ALONE and stops. That sink is what replaces the old centroid fallback:
    because a relative cutoff always keeps at least the best match, no pair can
    be left unassigned, so the fallback stage is gone entirely rather than
    rerouted. Previously it guaranteed every unmatched junk pair was forced into
    some real scenario's rubric.

    Returns trigger vecs so embed_and_store_pairs can reuse them.
    """
    if not pairs:
        return []

    trigger_texts = [p["trigger_text"] for p in pairs]
    trigger_vecs = embedder.embed_query(trigger_texts)

    if not scenario_map:
        return trigger_vecs

    tuning = load_tuning().layer_b
    scenario_keys, scenario_vecs = _build_scenario_vecs(scenario_map)
    is_sink = is_sink_flags(scenario_map, scenario_keys)

    T = np.array(trigger_vecs)
    S = np.array(scenario_vecs)
    T_norm = T / (np.linalg.norm(T, axis=1, keepdims=True) + 1e-10)
    S_norm = S / (np.linalg.norm(S, axis=1, keepdims=True) + 1e-10)
    sim_matrix = T_norm @ S_norm.T  # (n_pairs, n_scenarios)

    def _assign(pair, keys):
        pair["scenario_keys"] = keys
        pair["scenario_key"] = keys[0]
        pair["scenario_id"] = scenario_map[keys[0]]["scenario_id"]

    # The per-pair rule lives in shared.relative_match.flat_pick, not inline here.
    #
    # This loop used to carry its own copy of the rule, which meant `sink_margin_delta` --
    # added to flat_pick and tuning.yaml as the one routing lever the evidence positively
    # endorses -- was INERT on the primary path: production read the knob from tuning.yaml
    # and then ignored it. A configured value that reads as authoritative while doing nothing
    # is the failure class this project has hit twice already (the retired ego_trap/settings.py
    # and layer_a.min_content_words).
    #
    # The substitution is safe because it changes nothing at the shipped value. Proven by
    # calibration/sink_margin_delta_identity.py over the LIVE corpus: 12,444/12,444 pairs
    # produce an identical ordered `scenario_keys` list -- real scenario rows with their real
    # is_coachable flags, real trigger text, real cached vectors. (The pre-existing synthetic
    # proof, 400 randomized cases in tests/test_relative_match.py, covers the rule itself.)
    #
    # The sink short-circuit that used to be spelled out here still applies, inside flat_pick:
    # a junk trigger whose closest match is machinery belongs only there, because letting it
    # also match real scenarios is exactly how backchannel ended up in strategic rubrics.
    #
    # *** DO NOT SET sink_margin_delta TO A NON-ZERO VALUE without sweeping it against a
    # judged sample larger than the 80 turns that exist. *** Wiring the knob and choosing its
    # value are different acts; only the first is done.
    for i, pair in enumerate(pairs):
        _assign(pair, _flat_pick(
            sim_matrix[i],
            scenario_keys,
            is_sink,
            tuning.max_scenarios_per_pair,
            tuning.relative_margin,
            tuning.sink_margin_delta,
        ))

    return trigger_vecs


def assign_scenarios_two_stage(
    pairs: list[dict],
    scenario_map: dict[str, dict],
    primary_topic_map: dict[str, dict],
    config: Config,
    strategy: str,
) -> list[list[float]]:
    """Primary-topic-first variant of assign_scenarios: strict / soft / fallback.

    See docs/superpowers/specs/2026-07-30-layer-b-two-stage-matching-design.md.
    UNCALIBRATED as of 2026-07-30 -- primary_topics is empty until a real
    pipeline run happens, so this has only been exercised against synthetic
    vectors in tests/test_two_stage_matching.py, never dry-run-compared
    against flat matching on real data. Kept fully separate from
    assign_scenarios (flat) rather than folded in, so that already-calibrated
    function stays untouched.

    Stage 1 (shared by all three strategies): narrow to the trigger's own
    primary_topic(s) within primary_topic_relative_margin of its best match.
    The sink short-circuit is untouched -- exactly like flat matching, it is
    decided from the raw subtopic best match BEFORE stage 1 ever runs, so a
    junk trigger still files to its sink alone regardless of strategy.
    """
    if not pairs:
        return []

    trigger_texts = [p["trigger_text"] for p in pairs]
    trigger_vecs = embedder.embed_query(trigger_texts)

    if not scenario_map or not primary_topic_map:
        return trigger_vecs

    tuning = load_tuning().layer_b
    scenario_keys, scenario_vecs = _build_scenario_vecs(scenario_map)
    is_sink = is_sink_flags(scenario_map, scenario_keys)
    pt_of = [scenario_map[k].get("primary_topic_key") for k in scenario_keys]

    pt_keys, pt_vecs = _build_primary_topic_vecs(primary_topic_map)
    pt_index = {k: i for i, k in enumerate(pt_keys)}

    T = np.array(trigger_vecs)
    S = np.array(scenario_vecs)
    PT = np.array(pt_vecs)
    T_norm = T / (np.linalg.norm(T, axis=1, keepdims=True) + 1e-10)
    S_norm = S / (np.linalg.norm(S, axis=1, keepdims=True) + 1e-10)
    PT_norm = PT / (np.linalg.norm(PT, axis=1, keepdims=True) + 1e-10)
    sim_matrix = T_norm @ S_norm.T        # (n_pairs, n_scenarios)
    pt_sim_matrix = T_norm @ PT_norm.T    # (n_pairs, n_primary_topics)
    no_sink = [False] * len(pt_keys)

    def _assign(pair, keys):
        pair["scenario_keys"] = keys
        pair["scenario_key"] = keys[0]
        pair["scenario_id"] = scenario_map[keys[0]]["scenario_id"]

    for i, pair in enumerate(pairs):
        sims = sim_matrix[i]
        order = np.argsort(sims)[::-1]
        best_j = int(order[0])

        # Same rule as flat: a junk trigger belongs to its sink alone, decided
        # from the raw subtopic match, ignoring the primary_topic stage.
        if is_sink[best_j]:
            _assign(pair, [scenario_keys[best_j]])
            continue

        kept_pt = set(_topk_pick(
            pt_sim_matrix[i], pt_keys, no_sink,
            tuning.max_primary_topics_per_pair, tuning.primary_topic_relative_margin,
        ) or [])
        restrict_to = {j for j, pt in enumerate(pt_of) if pt in kept_pt}

        strict_kept = _topk_pick(
            sims, scenario_keys, is_sink, tuning.max_scenarios_per_pair,
            tuning.relative_margin, restrict_to=restrict_to,
        ) or [scenario_keys[best_j]]

        if strategy == "strict":
            _assign(pair, strict_kept)
        elif strategy == "fallback":
            top1_sim = float(sims[scenario_keys.index(strict_kept[0])])
            if top1_sim < tuning.two_stage_fallback_floor:
                flat_kept = _topk_pick(
                    sims, scenario_keys, is_sink, tuning.max_scenarios_per_pair,
                    tuning.relative_margin,
                ) or [scenario_keys[best_j]]
                _assign(pair, flat_kept)
            else:
                _assign(pair, strict_kept)
        elif strategy == "soft":
            blended = np.array([
                float(sims[j]) * float(pt_sim_matrix[i][pt_index[pt_of[j]]])
                if pt_of[j] in pt_index else 0.0
                for j in range(len(scenario_keys))
            ])
            soft_kept = _topk_pick(
                blended, scenario_keys, is_sink, tuning.max_scenarios_per_pair,
                tuning.relative_margin,
            ) or [scenario_keys[best_j]]
            _assign(pair, soft_kept)
        else:
            raise ValueError(f"unknown matching strategy: {strategy!r}")

    return trigger_vecs


def assign_scenarios_with_sink_rescue(
    pairs: list[dict],
    scenario_map: dict[str, dict],
    config: Config,
    strategy: str,
    turns: list[Turn] | None = None,
) -> tuple[list[list[float]], list[list[float]]]:
    """Sink-rescue variant of assign_scenarios: response_only / or_rule / blended /
    content_gate_narrow.

    See docs/superpowers/specs/2026-08-04-layer-b-sink-rescue-design.md for the problem
    this solves (sink absorption discarding real content whose RESPONSE, not trigger,
    carries the value) and why each strategy is shaped this way.

    response_only/or_rule/blended are the original cosine-floor-gated strategies (rounds
    1-2, both measured and found not to separate real content from junk -- kept for
    historical reproducibility, not recommended). content_gate_narrow is Status update 3's
    pivot: the gate deciding WHETHER to look at a sink-bound pair's response is
    concrete_content_density + preceding_turn_is_question (a borderline tie-break only),
    not a cosine floor -- routing once gated in is untouched, still _topk_pick on the
    response embedding. `turns` (the full per-call turn list, in the same order
    extract_pairs consumed) is required for content_gate_narrow/content_gate_broad's
    preceding_turn_is_question check; every other strategy ignores it.

    UNCALIBRATED as of 2026-08-04/05 -- every sink_rescue_* tuning key here is a
    placeholder until compare_sink_rescue.py / label_trigger_quality_sample.py measure
    the real bands. Kept fully separate from assign_scenarios (flat) -- that function's
    own calibration (relative_margin=0.95, etc.) is untouched by this code.

    sink_rescue_response_min_similarity and sink_rescue_trigger_weak_floor are deliberately
    separate tuning keys, not one shared value: the former gates a RESPONSE-vs-scenario
    (document-vs-document) similarity, the latter a TRIGGER-vs-scenario (query-vs-document)
    similarity -- measured, non-comparable bands (see tuning.yaml's comments on each key).

    Returns (trigger_vecs, response_vecs) so a future wired-in caller could reuse both,
    mirroring assign_scenarios's existing trigger_vecs reuse into embed_and_store_pairs.
    """
    if not pairs:
        return [], []

    trigger_texts = [p["trigger_text"] for p in pairs]
    response_texts = [p["response_text"] for p in pairs]
    trigger_vecs = embedder.embed_query(trigger_texts)
    response_vecs = embedder.embed_document(response_texts)

    if not scenario_map:
        return trigger_vecs, response_vecs

    tuning = load_tuning().layer_b
    scenario_keys, scenario_vecs = _build_scenario_vecs(scenario_map)
    is_sink = is_sink_flags(scenario_map, scenario_keys)

    T = np.array(trigger_vecs)
    R = np.array(response_vecs)
    S = np.array(scenario_vecs)
    T_norm = T / (np.linalg.norm(T, axis=1, keepdims=True) + 1e-10)
    R_norm = R / (np.linalg.norm(R, axis=1, keepdims=True) + 1e-10)
    S_norm = S / (np.linalg.norm(S, axis=1, keepdims=True) + 1e-10)
    trigger_sims = T_norm @ S_norm.T
    response_sims = R_norm @ S_norm.T

    def _assign(pair, keys):
        pair["scenario_keys"] = keys
        pair["scenario_key"] = keys[0]
        pair["scenario_id"] = scenario_map[keys[0]]["scenario_id"]

    def _response_rescue(i):
        r_kept = _topk_pick(
            response_sims[i], scenario_keys, is_sink,
            tuning.max_scenarios_per_pair, tuning.sink_rescue_relative_margin,
        )
        if r_kept is None:
            return None
        r_best_sim = float(response_sims[i][scenario_keys.index(r_kept[0])])
        if r_best_sim < tuning.sink_rescue_response_min_similarity:
            return None
        return r_kept

    for i, pair in enumerate(pairs):
        t_sims = trigger_sims[i]
        t_best_j = int(np.argsort(t_sims)[::-1][0])

        if strategy == "response_only":
            if is_sink[t_best_j]:
                rescued = _response_rescue(i)
                _assign(pair, rescued or [scenario_keys[t_best_j]])
            else:
                _assign(pair, _flat_pick(
                    t_sims, scenario_keys, is_sink,
                    tuning.max_scenarios_per_pair, tuning.relative_margin,
                ))
        elif strategy == "or_rule":
            if float(t_sims[t_best_j]) < tuning.sink_rescue_trigger_weak_floor:
                rescued = _response_rescue(i)
                if rescued is not None:
                    _assign(pair, rescued)
                    continue
            _assign(pair, _flat_pick(
                t_sims, scenario_keys, is_sink,
                tuning.max_scenarios_per_pair, tuning.relative_margin,
            ))
        elif strategy == "blended":
            alpha = tuning.sink_rescue_blend_alpha
            blend = alpha * T_norm[i] + (1.0 - alpha) * R_norm[i]
            blend = blend / (np.linalg.norm(blend) + 1e-10)
            blend_sims = S_norm @ blend
            _assign(pair, _flat_pick(
                blend_sims, scenario_keys, is_sink,
                tuning.max_scenarios_per_pair, tuning.relative_margin,
            ))
        elif strategy == "content_gate_narrow":
            if not is_sink[t_best_j]:
                _assign(pair, _flat_pick(
                    t_sims, scenario_keys, is_sink,
                    tuning.max_scenarios_per_pair, tuning.relative_margin,
                ))
                continue
            response = pair["response_text"]
            if tq.content_word_count(response) < tuning.sink_rescue_density_min_words:
                rescue = False
            else:
                density = tq.concrete_content_density(response)
                if density >= tuning.sink_rescue_density_threshold:
                    rescue = True
                elif density < tuning.sink_rescue_density_borderline_floor:
                    rescue = False
                else:
                    rescue = turns is not None and tq.preceding_turn_is_question(
                        turns, pair["turn_index"],
                    )
            if rescue:
                r_kept = _topk_pick(
                    response_sims[i], scenario_keys, is_sink,
                    tuning.max_scenarios_per_pair, tuning.sink_rescue_relative_margin,
                )
                _assign(pair, r_kept or [scenario_keys[t_best_j]])
            else:
                _assign(pair, [scenario_keys[t_best_j]])
        else:
            raise ValueError(f"unknown sink-rescue strategy: {strategy!r}")

    return trigger_vecs, response_vecs


def embed_and_store_pairs(
    pairs: list[dict],
    conn: psycopg.Connection,
    config: Config,
    trigger_vecs: list[list[float]] | None = None,
) -> list[int]:
    if not pairs:
        return []
    pair_ids = [storage.insert_kb_pair(conn, p) for p in pairs]
    for i, pair in enumerate(pairs):
        pair["pair_id"] = pair_ids[i]
    if trigger_vecs is None:
        trigger_vecs = embedder.embed_query([p["trigger_text"] for p in pairs])
    response_vecs = embedder.embed_document([p["response_text"] for p in pairs])
    for i, pair in enumerate(pairs):
        pair["trigger_vec"] = trigger_vecs[i]
        pair["response_vec"] = response_vecs[i]
    pinecone_store.upsert_pairs(config.pinecone_api_key, config.pinecone_index_name, pairs)
    return pair_ids
