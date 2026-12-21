from __future__ import annotations

import math
import platform
import re
import statistics
import threading
import zlib
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.app.services.excerpt_engine import WORD_TOKEN_RE

FEATURE_SCHEMA_VERSION = "4.0"
AI_SCORING_METHOD = "arh_local_statistical_v2"

# ---------------------------------------------------------------------------
# Curated Computational Linguistics Lexicons (100% local, zero external APIs)
# ---------------------------------------------------------------------------

FUNCTION_WORDS = {
    "the", "of", "and", "to", "in", "a", "is", "that", "for", "it", "as", "was", "with", "be", "by",
    "on", "not", "he", "i", "this", "are", "or", "his", "from", "at", "which", "but", "have", "an",
    "had", "they", "you", "were", "their", "one", "all", "we", "can", "her", "has", "there", "been",
    "if", "more", "when", "will", "would", "who", "so", "no", "into", "than", "also", "such", "may",
    "should", "could", "must", "however", "therefore", "thus", "although", "whereas", "while", "since",
    "because", "between", "through", "during", "within", "without", "among", "under", "over", "after",
    "before", "about", "these", "those", "its", "our", "them", "being", "does", "did",
}

SUBORDINATORS = {
    "although", "though", "whereas", "while", "because", "since", "unless", "until", "whenever",
    "wherever", "whether", "provided", "assuming", "that", "which", "who", "whom", "whose", "if",
}

FIRST_PERSON_PRONOUNS = {"i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"}
SECOND_PERSON_PRONOUNS = {"you", "your", "yours", "yourself", "yourselves"}
THIRD_PERSON_PRONOUNS = {"he", "him", "his", "himself", "she", "her", "hers", "herself", "it", "its", "itself", "they", "them", "their", "theirs", "themselves"}
DEMONSTRATIVES = {"this", "that", "these", "those"}
ARTICLES = {"a", "an", "the"}
MODAL_VERBS = {"can", "could", "may", "might", "must", "shall", "should", "will", "would"}

# Coxhead Academic Word List (AWL) high-frequency headwords & inflections (representative core)
ACADEMIC_WORD_LIST = {
    "analysis", "analyze", "analyzed", "approach", "approaches", "area", "assessment", "assume",
    "assumed", "authority", "available", "benefit", "concept", "concepts", "consistent", "constitutional",
    "context", "contract", "create", "created", "data", "definition", "derived", "distribution",
    "economic", "environment", "environmental", "established", "estimate", "estimated", "evidence",
    "export", "factors", "financial", "formula", "function", "identified", "income", "indicate",
    "indicated", "indicates", "individual", "interpretation", "involved", "issues", "labor", "labour",
    "legal", "legislation", "major", "method", "methodology", "methods", "occur", "percent", "percentage",
    "period", "policy", "principle", "principles", "procedure", "procedures", "process", "required",
    "research", "response", "role", "section", "sector", "significant", "significantly", "similar",
    "source", "specific", "structure", "theory", "theoretical", "variable", "variables", "achieve",
    "acquisition", "administration", "affect", "appropriate", "aspects", "assistance", "categories",
    "chapter", "commission", "community", "complex", "computer", "conclusion", "conduct", "conducted",
    "consequences", "construction", "consumer", "credit", "cultural", "design", "distinction",
    "elements", "equation", "evaluation", "features", "final", "focus", "impact", "injury",
    "institute", "institution", "institutional", "investment", "items", "journal", "maintenance",
    "normal", "obtained", "participation", "perceived", "positive", "potential", "previous", "primary",
    "purchase", "range", "region", "regional", "regulations", "relevant", "resident", "resources",
    "restricted", "security", "select", "selected", "site", "strategies", "strategy", "survey",
    "text", "traditional", "transfer", "alternative", "circumstances", "comments", "compensation",
    "components", "consent", "considerable", "constant", "constraints", "contribution", "convention",
    "coordination", "core", "corporate", "corresponding", "criteria", "deduction", "demonstrate",
    "demonstrated", "document", "dominant", "emphasis", "ensure", "excluded", "framework", "funds",
    "illustrated", "immigration", "implies", "initial", "instance", "interaction", "justification",
    "layer", "link", "location", "maximum", "minorities", "negative", "outcomes", "partnership",
    "philosophy", "physical", "proportion", "published", "reaction", "registered", "reliance",
    "removed", "scheme", "sequence", "shift", "specified", "sufficient", "task", "technical",
    "techniques", "technology", "validity", "volume", "hypothesis", "empirical", "qualitative",
    "quantitative", "correlation", "regression", "variance", "sample", "sampling", "population",
    "parameter", "parameters", "framework", "paradigm", "phenomenon", "findings", "literature",
    "objective", "objectives", "implementation", "intervention", "governance", "sustainability",
}

NOMINALIZATION_SUFFIXES = ("tion", "sion", "ment", "ness", "ity", "ance", "ence", "ism", "ship")

# Academic hedging & epistemic stance markers (Hyland 1998)
HEDGING_WORDS = {
    "suggest", "suggests", "suggested", "indicate", "indicates", "indicated", "appear", "appears",
    "appeared", "seem", "seems", "seemed", "likely", "unlikely", "possible", "possibly", "probable",
    "probably", "potential", "potentially", "perhaps", "maybe", "approximately", "roughly", "around",
    "generally", "largely", "mostly", "partially", "relatively", "somewhat", "arguably", "presumably",
    "tend", "tends", "tended", "assume", "assumes", "assumed", "estimate", "estimated", "may", "might",
    "could", "would", "uncertain", "tentative", "plausible",
}

# Academic certainty boosters (Hyland 1998)
BOOSTER_WORDS = {
    "clearly", "obviously", "undoubtedly", "certainly", "definitely", "necessarily", "always", "never",
    "proves", "proved", "proven", "demonstrates", "demonstrated", "confirms", "confirmed", "establishes",
    "established", "essential", "crucial", "vital", "fundamental", "significant", "significantly",
    "substantially", "strongly", "highly", "evidently", "indeed", "notably", "remarkably",
}

# Discourse connective categories (Halliday & Hasan / Penn Discourse Treebank)
ADDITIVE_TRANSITIONS = {
    "furthermore", "moreover", "additionally", "besides", "also", "likewise", "similarly",
}
ADDITIVE_PHRASES = ("in addition", "as well as", "not only", "in the same way")

ADVERSATIVE_TRANSITIONS = {
    "however", "nevertheless", "nonetheless", "whereas", "although", "though", "conversely",
    "instead", "yet", "still", "despite", "notwithstanding",
}
ADVERSATIVE_PHRASES = ("on the other hand", "in contrast", "by contrast", "even though", "in spite of")

CAUSAL_TRANSITIONS = {
    "therefore", "thus", "consequently", "hence", "accordingly", "because", "since",
}
CAUSAL_PHRASES = ("as a result", "due to", "owing to", "for this reason", "leads to", "results in")

TEMPORAL_SEQ_TRANSITIONS = {
    "firstly", "secondly", "thirdly", "finally", "subsequently", "meanwhile", "previously",
    "initially", "ultimately", "thereafter", "simultaneously",
}
TEMPORAL_SEQ_PHRASES = ("in conclusion", "in summary", "to conclude", "to summarize", "first of all")

# Excess lexical & discourse markers documented in LLM academic prose studies
# (e.g., Liang et al. 2024; Kobak et al. 2024) — used ONLY as transparent statistical signals.
LLM_SINGLE_WORD_MARKERS = {
    "delve", "delves", "delving", "delved", "tapestry", "pivotal", "multifaceted",
    "underscore", "underscores", "underscoring", "underscored", "nuanced", "realm",
    "paramount", "testament", "foster", "fosters", "fostering", "leverage", "leveraging",
    "intricate", "holistic", "streamline", "streamlining", "noteworthy", "commendable",
    "meticulous", "meticulously", "ever-evolving", "boast", "boasts", "cornerstone",
    "synergy", "unprecedented", "groundbreaking", "transformative", "embark", "beacon",
    "furthermore", "moreover", "additionally", "consequently", "nonetheless", "ultimately",
}

LLM_PHRASE_MARKERS = (
    "in conclusion",
    "it is worth noting",
    "it is important to note",
    "plays a crucial role",
    "plays a pivotal role",
    "shed light on",
    "sheds light on",
    "a comprehensive understanding",
    "pave the way",
    "in summary",
    "on the other hand",
    "in today's",
    "a wide range of",
    "serves as a testament",
    "highlights the importance",
    "underscores the importance",
)

TRANSITION_STARTERS = {
    "furthermore", "moreover", "additionally", "however", "consequently", "therefore",
    "thus", "nonetheless", "nevertheless", "overall", "ultimately", "specifically",
    "notably", "importantly", "finally", "secondly", "thirdly", "firstly",
}

# Commonwealth / Kenyan British English lexical & orthographic markers
BRITISH_SPELLING_WORDS = {
    "organisation", "organisations", "organisational", "organize", "analyse", "analysed", "analysing",
    "behaviour", "behaviours", "behavioural", "labour", "favour", "favourable", "colour", "colours",
    "programme", "programmes", "centre", "centres", "centred", "modelling", "modelled", "fulfilment",
    "fulfil", "fulfilled", "utilised", "utilising", "utilisation", "recognised", "recognising",
    "prioritise", "prioritised", "minimise", "minimised", "maximise", "maximised", "emphasise",
    "emphasised", "standardised", "standardisation", "characterised", "categorised", "specialised",
    "realised", "mobilised", "harmonised", "decentralised", "privatised", "urbanisation",
    "globalisation", "modernisation", "industrialisation", "optimisation", "counselling", "travelling",
    "labelled", "labelling", "enrolment", "defence", "licence", "practise", "catalogue", "dialogue",
    "paediatric", "anaemia", "haemorrhage", "diarrhoea", "oedema", "foetus", "judgement", "acknowledgement",
}
BRITISH_SUFFIX_RE = re.compile(r"\b[a-z]{5,}(?:isation|isations|ised|ising|our|ours)\b")

# Canonical Kenyan university thesis & research report formulaic framing phrases (Chapters 1–5)
KENYAN_FORMULAIC_THESIS_PHRASES = (
    "the study sought to",
    "the study established that",
    "the study revealed that",
    "the study found that",
    "the study recommends that",
    "the study concluded that",
    "the study adopted",
    "the findings revealed that",
    "the findings indicated that",
    "the findings show that",
    "according to the findings",
    "based on the findings",
    "the results indicate that",
    "the results showed that",
    "it can be concluded that",
    "it was observed that",
    "it was noted that",
    "this implies that",
    "in line with",
    "in agreement with",
    "concurred with",
    "descriptive research design",
    "descriptive survey design",
    "target population",
    "sample size",
    "stratified random sampling",
    "purposive sampling",
    "data was collected",
    "data were collected",
    "questionnaires were administered",
    "statistical package for social sciences",
    "in partial fulfilment",
    "in partial fulfillment",
    "background of the study",
    "statement of the problem",
    "significance of the study",
    "scope of the study",
    "conceptual framework",
    "theoretical framework",
)

# High-frequency general English core words (for Liang et al. 2023 common-word coverage / L2 perplexity proxy)
COMMON_CORE_ENGLISH_WORDS = FUNCTION_WORDS | {
    "time", "year", "years", "people", "way", "day", "man", "thing", "woman", "life", "child", "world",
    "school", "state", "family", "student", "students", "group", "country", "problem", "hand", "part",
    "place", "case", "week", "company", "system", "program", "question", "work", "government", "number",
    "night", "point", "home", "water", "room", "mother", "area", "money", "story", "fact", "month",
    "lot", "right", "study", "book", "eye", "job", "word", "business", "issue", "side", "kind", "head",
    "house", "service", "friend", "father", "power", "hour", "game", "line", "end", "member", "law",
    "car", "city", "community", "name", "president", "team", "minute", "idea", "kid", "body",
    "information", "back", "parent", "face", "others", "level", "office", "door", "health", "person",
    "art", "war", "history", "party", "result", "results", "change", "morning", "reason", "research",
    "girl", "guy", "moment", "air", "teacher", "force", "education", "make", "know", "take", "see",
    "come", "think", "look", "want", "give", "use", "used", "find", "found", "tell", "ask", "seem",
    "feel", "try", "leave", "call", "good", "new", "first", "last", "long", "great", "little", "own",
    "other", "old", "big", "high", "different", "small", "large", "next", "early", "young", "important",
    "few", "public", "bad", "same", "able", "show", "shown", "shows", "need", "needs", "help", "data",
    "management", "performance", "development", "financial", "economic", "social", "market", "growth",
    "policy", "model", "table", "figure", "effect", "impact", "factors", "analysis", "report", "kenya",
    "kenyan", "county", "national", "local", "sector", "process", "quality", "access", "support",
    "training", "skills", "staff", "employees", "customers", "firm", "firms", "organization", "bank",
    "banks", "credit", "risk", "cost", "costs", "price", "income", "value", "rate", "rates", "total",
    "average", "mean", "percent", "percentage", "significant", "positive", "negative", "relationship",
    "influence", "role", "level", "levels", "based", "using", "found", "made", "well", "many", "much",
    "most", "very", "even", "only", "still", "just", "now", "then", "here", "where", "both", "each",
    "every", "some", "any", "few", "several", "various", "following", "given", "present", "current",
}

PUNCT_MARKS = (",", ".", ";", ":", "?", "!", "-", "(", ")", '"', "'")
CONTRACTION_RE = re.compile(r"\b[A-Za-z]+(?:'|’)(?:t|re|ve|ll|d|m|s)\b")
IN_TEXT_CITATION_RE = re.compile(
    r"(?:\([A-Z][A-Za-z\s,&.-]{1,45},?\s*(?:19|20)\d{2}[a-z]?(?:;\s*[A-Z][A-Za-z\s,&.-]{1,45},?\s*(?:19|20)\d{2}[a-z]?)*\)|\bet\s+al\.?,?\s*\(?(?:19|20)\d{2}\)?)"
)

# ---------------------------------------------------------------------------
# Flat Tabular Feature Schema (v3.0 — 114 flat columns across 9 dimensions)
# Preserves EVERY v2.0 column name for 100% backward compatibility!
# ---------------------------------------------------------------------------

STYLOMETRIC_CSV_COLUMNS: List[str] = [
    # Dimension 1: Length, Character & Sentence Distribution (16)
    "stylo_word_count",
    "stylo_sentence_count",
    "stylo_char_count",
    "stylo_paragraph_count",
    "stylo_avg_paragraph_words",
    "stylo_avg_sentence_length",
    "stylo_sentence_length_std",
    "stylo_sentence_length_variance",
    "stylo_sentence_length_median",
    "stylo_sentence_length_min",
    "stylo_sentence_length_max",
    "stylo_sentence_length_iqr",
    "stylo_sentence_length_skewness",
    "stylo_sentence_length_kurtosis",
    "stylo_short_sentence_ratio",
    "stylo_long_sentence_ratio",
    # Dimension 2: Word Morphology & Syllable Complexity (11)
    "stylo_avg_word_length",
    "stylo_word_length_std",
    "stylo_avg_syllables_per_word",
    "stylo_monosyllabic_word_ratio",
    "stylo_complex_word_ratio",
    "stylo_long_word_ratio",
    "stylo_very_long_word_ratio",
    "stylo_uppercase_word_ratio",
    "stylo_digit_token_ratio",
    "stylo_hyphenated_word_ratio",
    "stylo_contraction_per_1k",
    # Dimension 3: Lexical Richness & Length-Invariant Diversity (14)
    "stylo_vocab_size",
    "stylo_type_token_ratio",
    "stylo_mattr",
    "stylo_mtld",
    "stylo_guiraud_r",
    "stylo_carroll_cttr",
    "stylo_herdan_c",
    "stylo_maas_a2",
    "stylo_yules_k",
    "stylo_simpsons_d",
    "stylo_honores_r",
    "stylo_sichel_s",
    "stylo_hapax_count",
    "stylo_hapax_ratio",
    "stylo_dis_legomena_ratio",
    # Dimension 4: Function Words, Register Formality & Academic Voice (12)
    "stylo_function_word_ratio",
    "stylo_lexical_density",
    "stylo_content_to_function_ratio",
    "stylo_heylighen_formality_f",
    "stylo_nominalization_ratio",
    "stylo_academic_word_list_ratio",
    "stylo_first_person_pronoun_per_1k",
    "stylo_second_person_pronoun_per_1k",
    "stylo_third_person_pronoun_per_1k",
    "stylo_demonstrative_ratio",
    "stylo_article_ratio",
    "stylo_modal_verb_per_1k",
]

LINGUISTIC_CSV_COLUMNS: List[str] = [
    # Dimension 5: Punctuation Profile & Structural Rhythm (13)
    "ling_punctuation_per_100_words",
    "ling_punctuation_entropy",
    "ling_comma_per_100_words",
    "ling_semicolon_per_100_words",
    "ling_colon_per_100_words",
    "ling_dash_per_100_words",
    "ling_parenthesis_per_100_words",
    "ling_question_per_100_words",
    "ling_exclamation_per_100_words",
    "ling_quote_per_100_words",
    "ling_burstiness_index",
    "ling_burstiness_cv",
    "ling_burstiness_fano_factor",
    "ling_burstiness_rolling_std_cv",
    "ling_paragraph_length_cv",
    "ling_sentence_length_gini",
    "ling_adjacent_sent_len_diff_mean",
    # Dimension 6: Syntactic Complexity, Voice & Parse Tree Depth (13)
    "ling_subordinators_per_sentence",
    "ling_mean_dependency_distance",
    "ling_max_dependency_distance",
    "ling_dependency_distance_std",
    "ling_mean_parse_tree_depth",
    "ling_max_parse_tree_depth",
    "ling_clauses_per_sentence_est",
    "ling_relative_clause_per_sentence",
    "ling_adv_clause_per_sentence",
    "ling_prep_phrase_per_sentence",
    "ling_passive_voice_ratio",
    "ling_noun_chunk_avg_length",
    "ling_left_branching_ratio",
    # Dimension 7: Readability Indices (6)
    "ling_flesch_reading_ease",
    "ling_flesch_kincaid_grade",
    "ling_automated_readability_index",
    "ling_gunning_fog",
    "ling_smog_index",
    "ling_coleman_liau_index",
    # Dimension 8: Fine-Grained POS Distribution & Syntactic Diversity (14)
    "ling_pos_noun_ratio",
    "ling_pos_propn_ratio",
    "ling_pos_verb_ratio",
    "ling_pos_aux_ratio",
    "ling_pos_adj_ratio",
    "ling_pos_adv_ratio",
    "ling_pos_pron_ratio",
    "ling_pos_adp_ratio",
    "ling_pos_det_ratio",
    "ling_pos_cconj_ratio",
    "ling_pos_sconj_ratio",
    "ling_pos_num_ratio",
    "ling_pos_entropy",
    "ling_pos_bigram_entropy",
    # Dimension 8b: Discourse Stance, Transitions & Cohesion (8)
    "ling_hedging_per_1k",
    "ling_booster_per_1k",
    "ling_additive_transition_per_1k",
    "ling_adversative_transition_per_1k",
    "ling_causal_transition_per_1k",
    "ling_temporal_transition_per_1k",
    "ling_adjacent_sent_lexical_overlap",
    "ling_in_text_citation_per_1k",
]

AI_PREDICTABILITY_CSV_COLUMNS: List[str] = [
    # Dimension 9: Information-Theoretic Predictability, Entropy & Forensics (16)
    "ai_predictability_score",
    "ai_predictability_pct",
    "ai_predictability_band",
    "ai_shannon_token_entropy",
    "ai_normalized_token_entropy",
    "ai_char_entropy",
    "ai_bigram_conditional_entropy",
    "ai_trigram_conditional_entropy",
    "ai_sentence_entropy_std",
    "ai_local_perplexity_proxy",
    "ai_common_word_coverage_ratio",
    "ai_word_rarity_ratio",
    "ai_compression_ratio",
    "ai_lz_predictability_index",
    "ai_sentence_uniformity_score",
    "ai_ngram_repetition_rate",
    "ai_trigram_repetition_rate",
    "ai_sentence_starter_uniformity",
    "ai_discourse_marker_per_1k",
    "ai_scoring_method",
]

KENYAN_L2_ACADEMIC_CSV_COLUMNS: List[str] = [
    # Dimension 10: Kenyan / Commonwealth Academic Writing & L2-ESL Stylometric Markers (8)
    "ke_british_spelling_per_1k",
    "ke_formulaic_thesis_phrases_per_1k",
    "ke_discourse_connective_total_per_1k",
    "ke_discourse_starter_ratio",
    "ke_lexical_repetition_window_ratio",
    "ke_article_to_noun_ratio",
    "ke_preposition_density",
    "ke_mean_clause_length_words",
]

STYLOMETRIC_AI_CSV_COLUMNS: List[str] = (
    STYLOMETRIC_CSV_COLUMNS
    + LINGUISTIC_CSV_COLUMNS
    + AI_PREDICTABILITY_CSV_COLUMNS
    + KENYAN_L2_ACADEMIC_CSV_COLUMNS
)

# Non-numeric metadata columns excluded from statistical mean/SD/Cohen's-d comparison
NON_NUMERIC_FEATURE_COLUMNS = {"ai_predictability_band", "ai_scoring_method"}

# Human-readable dimension catalog for UI rendering & False-Positive Feature Analysis reports
FEATURE_DIMENSIONS: List[Dict[str, Any]] = [
    {
        "id": "sentence_structure",
        "label": "Sentence Length & Distribution",
        "hypothesis": "Low sentence variance, narrow IQR, or metronomic sentence rhythm frequently trigger AI false positives.",
        "columns": [
            "stylo_word_count", "stylo_sentence_count", "stylo_char_count",
            "stylo_paragraph_count", "stylo_avg_paragraph_words",
            "stylo_avg_sentence_length", "stylo_sentence_length_std", "stylo_sentence_length_variance",
            "stylo_sentence_length_median", "stylo_sentence_length_min", "stylo_sentence_length_max",
            "stylo_sentence_length_iqr", "stylo_sentence_length_skewness", "stylo_sentence_length_kurtosis",
            "stylo_short_sentence_ratio", "stylo_long_sentence_ratio",
        ],
    },
    {
        "id": "word_morphology",
        "label": "Word Morphology & Syllable Complexity",
        "hypothesis": "Uniform word length, absence of contractions, or formulaic polysyllabic academic vocabulary can resemble LLM prose.",
        "columns": [
            "stylo_avg_word_length", "stylo_word_length_std", "stylo_avg_syllables_per_word",
            "stylo_monosyllabic_word_ratio", "stylo_complex_word_ratio",
            "stylo_long_word_ratio", "stylo_very_long_word_ratio",
            "stylo_uppercase_word_ratio", "stylo_digit_token_ratio",
            "stylo_hyphenated_word_ratio", "stylo_contraction_per_1k",
        ],
    },
    {
        "id": "lexical_richness",
        "label": "Lexical Richness & Vocabulary Diversity",
        "hypothesis": "Lower MTLD, higher Maas a2, lower hapax ratio, or high Yule's K (common in L2/structured theses) strongly correlate with AI detector false positives.",
        "columns": [
            "stylo_vocab_size", "stylo_type_token_ratio", "stylo_mattr", "stylo_mtld",
            "stylo_guiraud_r", "stylo_carroll_cttr", "stylo_herdan_c", "stylo_maas_a2",
            "stylo_yules_k", "stylo_simpsons_d", "stylo_honores_r", "stylo_sichel_s",
            "stylo_hapax_count", "stylo_hapax_ratio", "stylo_dis_legomena_ratio",
        ],
    },
    {
        "id": "formality_register",
        "label": "Register Formality, Nominalization & Voice",
        "hypothesis": "High Heylighen formality, heavy nominalization, zero 1st-person pronouns, and dense AWL words mirror LLM academic register.",
        "columns": [
            "stylo_function_word_ratio", "stylo_lexical_density", "stylo_content_to_function_ratio",
            "stylo_heylighen_formality_f", "stylo_nominalization_ratio", "stylo_academic_word_list_ratio",
            "stylo_first_person_pronoun_per_1k", "stylo_second_person_pronoun_per_1k",
            "stylo_third_person_pronoun_per_1k", "stylo_demonstrative_ratio",
            "stylo_article_ratio", "stylo_modal_verb_per_1k",
        ],
    },
    {
        "id": "punctuation_rhythm",
        "label": "Punctuation Profile & Burstiness",
        "hypothesis": "Low burstiness CV, narrow punctuation entropy, and smooth adjacent sentence-length transitions are primary detector signals.",
        "columns": [
            "ling_punctuation_per_100_words", "ling_punctuation_entropy",
            "ling_comma_per_100_words", "ling_semicolon_per_100_words",
            "ling_colon_per_100_words", "ling_dash_per_100_words",
            "ling_parenthesis_per_100_words", "ling_question_per_100_words",
            "ling_exclamation_per_100_words", "ling_quote_per_100_words",
            "ling_burstiness_index", "ling_burstiness_cv",
            "ling_burstiness_fano_factor", "ling_burstiness_rolling_std_cv",
            "ling_paragraph_length_cv", "ling_sentence_length_gini",
            "ling_adjacent_sent_len_diff_mean",
        ],
    },
    {
        "id": "syntactic_complexity",
        "label": "Syntactic Complexity, Passive Voice & Parse Trees",
        "hypothesis": "High passive voice, standardized clause depth, and uniform dependency structures increase false AI flags in formal theses.",
        "columns": [
            "ling_subordinators_per_sentence", "ling_mean_dependency_distance",
            "ling_max_dependency_distance", "ling_dependency_distance_std",
            "ling_mean_parse_tree_depth", "ling_max_parse_tree_depth",
            "ling_clauses_per_sentence_est", "ling_relative_clause_per_sentence",
            "ling_adv_clause_per_sentence", "ling_prep_phrase_per_sentence",
            "ling_passive_voice_ratio", "ling_noun_chunk_avg_length", "ling_left_branching_ratio",
        ],
    },
    {
        "id": "readability",
        "label": "Readability & Complexity Indices",
        "hypothesis": "Readability grade and fog indices capture syntactic/lexical density thresholds sensitive to neural detectors.",
        "columns": [
            "ling_flesch_reading_ease", "ling_flesch_kincaid_grade",
            "ling_automated_readability_index", "ling_gunning_fog",
            "ling_smog_index", "ling_coleman_liau_index",
        ],
    },
    {
        "id": "pos_and_discourse",
        "label": "POS Distributions, Discourse Transitions & Cohesion",
        "hypothesis": "Low POS-bigram entropy, frequent formal discourse transitions (furthermore/moreover/therefore), and high adjacent cohesion often trigger detectors.",
        "columns": [
            "ling_pos_noun_ratio", "ling_pos_propn_ratio", "ling_pos_verb_ratio", "ling_pos_aux_ratio",
            "ling_pos_adj_ratio", "ling_pos_adv_ratio", "ling_pos_pron_ratio", "ling_pos_adp_ratio",
            "ling_pos_det_ratio", "ling_pos_cconj_ratio", "ling_pos_sconj_ratio", "ling_pos_num_ratio",
            "ling_pos_entropy", "ling_pos_bigram_entropy",
            "ling_hedging_per_1k", "ling_booster_per_1k",
            "ling_additive_transition_per_1k", "ling_adversative_transition_per_1k",
            "ling_causal_transition_per_1k", "ling_temporal_transition_per_1k",
            "ling_adjacent_sent_lexical_overlap", "ling_in_text_citation_per_1k",
        ],
    },
    {
        "id": "information_theory",
        "label": "Information-Theoretic Predictability & Repetition",
        "hypothesis": "Lower token/character/bigram entropy, higher LZ compressibility, and repeated sentence starters directly correlate with perplexity-based AI detectors.",
        "columns": [
            "ai_predictability_score", "ai_predictability_pct", "ai_predictability_band",
            "ai_shannon_token_entropy", "ai_normalized_token_entropy", "ai_char_entropy",
            "ai_bigram_conditional_entropy", "ai_trigram_conditional_entropy",
            "ai_sentence_entropy_std", "ai_local_perplexity_proxy",
            "ai_common_word_coverage_ratio", "ai_word_rarity_ratio",
            "ai_compression_ratio", "ai_lz_predictability_index", "ai_sentence_uniformity_score",
            "ai_ngram_repetition_rate", "ai_trigram_repetition_rate",
            "ai_sentence_starter_uniformity", "ai_discourse_marker_per_1k",
        ],
    },
    {
        "id": "kenyan_academic_l2",
        "label": "Kenyan Academic & L2-ESL Stylometric Markers",
        "hypothesis": "British/Kenyan orthography, institutional thesis boilerplate ('the study sought to', 'the findings revealed that'), local lexical recycling, and L2 article/clause patterns systematically elevate AI detector false positives on genuine Kenyan theses.",
        "columns": [
            "ke_british_spelling_per_1k",
            "ke_formulaic_thesis_phrases_per_1k",
            "ke_discourse_connective_total_per_1k",
            "ke_discourse_starter_ratio",
            "ke_lexical_repetition_window_ratio",
            "ke_article_to_noun_ratio",
            "ke_preposition_density",
            "ke_mean_clause_length_words",
        ],
    },
]

_SPACY_NLP = None
_SPACY_INFO: Dict[str, str] = {}
_SPACY_LOAD_LOCK = threading.Lock()


def _load_spacy():
    global _SPACY_NLP, _SPACY_INFO
    if _SPACY_NLP is not None:
        return _SPACY_NLP if _SPACY_NLP is not False else None
    with _SPACY_LOAD_LOCK:
        if _SPACY_NLP is not None:
            return _SPACY_NLP if _SPACY_NLP is not False else None
        try:
            import spacy

            spacy_ver = getattr(spacy, "__version__", "unknown")
            for model_name in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg"):
                try:
                    # Disable NER for speed — we need tokenizer, tagger, morphologizer, parser
                    _SPACY_NLP = spacy.load(model_name, disable=["ner"])
                    _SPACY_INFO = {
                        "library": "spacy",
                        "spacy_version": spacy_ver,
                        "model_name": model_name,
                        "model_version": str(_SPACY_NLP.meta.get("version", "unknown")),
                    }
                    return _SPACY_NLP
                except Exception:
                    continue
            _SPACY_NLP = spacy.blank("en")
            if "sentencizer" not in _SPACY_NLP.pipe_names:
                _SPACY_NLP.add_pipe("sentencizer")
            _SPACY_INFO = {
                "library": "spacy_blank_plus_heuristic",
                "spacy_version": spacy_ver,
                "model_name": "blank:en",
                "model_version": spacy_ver,
            }
            return _SPACY_NLP
        except Exception:
            _SPACY_NLP = False
            _SPACY_INFO = {
                "library": "arh_deterministic_stylometrics",
                "spacy_version": "not_installed",
                "model_name": "rule_based_fallback",
                "model_version": "1.0.0",
            }
            return None


def _count_syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    groups = re.findall(r"[aeiouy]{1,2}", w)
    return max(1, len(groups))


def _compute_mattr(tokens: List[str], window: int = 50) -> float:
    n = len(tokens)
    if n == 0:
        return 0.0
    if n <= window:
        return round(len(set(tokens)) / n, 4)
    counts = Counter(tokens[:window])
    ttr_sum = len(counts) / window
    steps = n - window
    for i in range(steps):
        out_tok = tokens[i]
        in_tok = tokens[i + window]
        counts[out_tok] -= 1
        if counts[out_tok] == 0:
            del counts[out_tok]
        counts[in_tok] += 1
        ttr_sum += len(counts) / window
    return round(ttr_sum / (steps + 1), 4)


def _mtld_one_pass(tokens: Sequence[str], threshold: float = 0.72) -> float:
    if not tokens:
        return 0.0
    factors = 0.0
    types: set[str] = set()
    tok_count = 0
    for tok in tokens:
        tok_count += 1
        types.add(tok)
        if (len(types) / tok_count) <= threshold:
            factors += 1.0
            types.clear()
            tok_count = 0
    if tok_count > 0:
        ttr = len(types) / tok_count
        if ttr < 1.0:
            factors += (1.0 - ttr) / max(1.0 - threshold, 1e-6)
    return len(tokens) / max(factors, 1.0)


def _compute_mtld(tokens: List[str], threshold: float = 0.72) -> float:
    """Bidirectional Measure of Textual Lexical Diversity (McCarthy & Jarvis 2010)."""
    if len(tokens) < 10:
        return 0.0
    fwd = _mtld_one_pass(tokens, threshold=threshold)
    bwd = _mtld_one_pass(list(reversed(tokens)), threshold=threshold)
    return round((fwd + bwd) / 2.0, 4)


def _quantile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]))


def _shannon_entropy_from_counts(counts: Counter) -> float:
    total = sum(counts.values())
    if total <= 0:
        return 0.0
    h = 0.0
    for c in counts.values():
        if c > 0:
            p = c / total
            h -= p * math.log2(p)
    return round(h, 4)


def _heuristic_pos_tag(tok: str) -> str:
    low = tok.lower()
    if low in {"the", "a", "an", "this", "that", "these", "those", "some", "any", "each", "every"}:
        return "DET"
    if low in {"in", "on", "at", "by", "for", "with", "from", "to", "of", "between", "through", "during", "among", "under", "over"}:
        return "ADP"
    if low in {"and", "or", "but", "nor", "yet"}:
        return "CCONJ"
    if low in SUBORDINATORS:
        return "SCONJ"
    if low in {"i", "we", "you", "he", "she", "it", "they", "them", "their", "our", "its", "his", "her"}:
        return "PRON"
    if low in {"is", "are", "was", "were", "be", "been", "being", "has", "have", "had", "can", "could", "will", "would", "shall", "should", "may", "might", "must"}:
        return "AUX"
    if re.match(r"^\d+(?:[.,]\d+)?$", low):
        return "NUM"
    if low.endswith("ly") and len(low) > 4:
        return "ADV"
    if low.endswith(("ing", "ed", "ize", "ise", "ate", "ify")) and len(low) > 4:
        return "VERB"
    if low.endswith(("ous", "ive", "al", "ic", "able", "ible", "ful", "less")) and len(low) > 4:
        return "ADJ"
    return "NOUN"


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _classify_ai_band(score: float) -> str:
    if score < 0.35:
        return "low_predictability_human_like"
    if score < 0.55:
        return "moderate_predictability"
    if score < 0.72:
        return "elevated_predictability"
    return "high_predictability_ai_like"


def _token_tree_depth(token: Any) -> int:
    depth = 0
    cur = token
    seen = 0
    while cur.head is not cur and seen < 64:
        depth += 1
        cur = cur.head
        seen += 1
    return depth


def compute_ai_predictability(
    raw_text: str,
    lower_tokens: List[str],
    sentences: List[str],
    *,
    burstiness_cv: float,
    punct_entropy: float,
    mattr: float,
) -> Dict[str, Any]:
    """Compute a transparent, 100% local, reproducible multi-signal statistical predictability profile.

    IMPORTANT SCIENTIFIC NOTE:
      This is a local statistical predictability index for exploratory comparison,
      NEVER ground-truth proof of AI authorship and NEVER used to filter out historical documents.
    """
    n = len(lower_tokens)
    if n == 0:
        return {
            "ai_predictability_score": 0.0,
            "ai_predictability_pct": 0.0,
            "ai_predictability_band": "insufficient_text",
            "shannon_token_entropy": 0.0,
            "normalized_token_entropy": 0.0,
            "char_entropy": 0.0,
            "bigram_conditional_entropy": 0.0,
            "trigram_conditional_entropy": 0.0,
            "sentence_entropy_std": 0.0,
            "local_perplexity_proxy": 0.0,
            "common_word_coverage_ratio": 0.0,
            "word_rarity_ratio": 0.0,
            "compression_ratio": 1.0,
            "lz_predictability_index": 0.0,
            "sentence_uniformity_score": 0.0,
            "ngram_repetition_rate": 0.0,
            "trigram_repetition_rate": 0.0,
            "sentence_starter_uniformity": 0.0,
            "discourse_marker_per_1k": 0.0,
            "scoring_method": AI_SCORING_METHOD,
            "component_scores": {},
        }

    # 1. Token Shannon entropy H(w), Pielou normalized entropy, and character entropy
    uni_counts = Counter(lower_tokens)
    v = len(uni_counts)
    shannon_h = 0.0
    for c in uni_counts.values():
        p = c / n
        shannon_h -= p * math.log2(p)
    norm_h = shannon_h / math.log2(v) if v > 1 else 0.0
    char_entropy = _shannon_entropy_from_counts(Counter(raw_text.lower()))

    # Smoothed empirical bigram conditional entropy H(w_t | w_{t-1}) & local perplexity proxy
    bigrams = [f"{lower_tokens[i]} {lower_tokens[i + 1]}" for i in range(max(0, n - 1))]
    trigrams = [f"{lower_tokens[i]} {lower_tokens[i + 1]} {lower_tokens[i + 2]}" for i in range(max(0, n - 2))]
    bi_counts = Counter(bigrams)
    tri_counts = Counter(trigrams)

    if len(bigrams) > 0:
        total_bi = len(bigrams)
        joint_h = -sum((c / total_bi) * math.log2(c / total_bi) for c in bi_counts.values())
        cond_h = max(0.0, joint_h - shannon_h)
        alpha = 0.1
        log_prob_sum = 0.0
        for i in range(total_bi):
            w_prev = lower_tokens[i]
            bg = bigrams[i]
            c_bg = max(bi_counts[bg] - 1, 0)
            c_prev = max(uni_counts[w_prev] - 1, 0)
            prob = (c_bg + alpha) / (c_prev + alpha * max(v, 10))
            log_prob_sum += -math.log2(max(prob, 1e-12))
        smoothed_cond_h = log_prob_sum / total_bi
        local_ppl = round(min(2.0 ** smoothed_cond_h, 9999.0), 4)
    else:
        cond_h = 0.0
        smoothed_cond_h = 0.0
        local_ppl = 1.0

    # Empirical trigram conditional entropy H(w_t | w_{t-2}, w_{t-1})
    if len(trigrams) > 0 and len(bigrams) > 0:
        total_tri = len(trigrams)
        joint_tri_h = -sum((c / total_tri) * math.log2(c / total_tri) for c in tri_counts.values())
        trigram_cond_h = round(max(0.0, joint_tri_h - joint_h), 4)
    else:
        trigram_cond_h = 0.0

    # Per-sentence token Shannon entropy dispersion ("perplexity burstiness")
    sent_entropies: List[float] = []
    for s in sentences:
        stoks = [t.lower() for t in WORD_TOKEN_RE.findall(s)]
        if len(stoks) >= 4:
            sent_entropies.append(_shannon_entropy_from_counts(Counter(stoks)))
    sentence_entropy_std = round(math.sqrt(statistics.pvariance(sent_entropies)), 4) if len(sent_entropies) >= 2 else 0.0

    # Common-core English vocabulary coverage & rare/specialized word ratio (Liang et al. 2023)
    common_hits = sum(1 for t in lower_tokens if t in COMMON_CORE_ENGLISH_WORDS)
    common_word_coverage = round(common_hits / max(n, 1), 4)
    word_rarity_ratio = round(
        sum(1 for t in lower_tokens if t not in COMMON_CORE_ENGLISH_WORDS and len(t) >= 5 and t.isalpha()) / max(n, 1),
        4,
    )

    entropy_predictability = _clamp01((9.2 - smoothed_cond_h) / 4.2)

    # 2. Length-calibrated DEFLATE (zlib level 9) compression predictability
    encoded = raw_text.encode("utf-8", errors="ignore")
    raw_len = max(len(encoded), 1)
    comp_len = len(zlib.compress(encoded, level=9))
    comp_ratio = comp_len / raw_len
    expected_human_ratio = max(0.32, 0.78 - 0.043 * math.log(max(raw_len, 64)))
    lz_predictability = _clamp01(0.45 + (expected_human_ratio - comp_ratio) * 3.8)

    # 3. Sentence-length uniformity (inverse burstiness CV)
    if len(sentences) >= 3:
        sentence_uniformity = _clamp01((0.68 - burstiness_cv) / 0.52)
    else:
        sentence_uniformity = 0.40

    # 4. N-gram repetition & sentence-starter uniformity
    repeated_bi = sum(c - 1 for c in bi_counts.values() if c > 1)
    repeated_tri = sum(c - 1 for c in tri_counts.values() if c > 1)
    trigram_rep_rate = repeated_tri / max(len(trigrams), 1)
    ngram_rep_rate = (
        (repeated_bi / max(len(bigrams), 1)) * 0.6
        + trigram_rep_rate * 0.4
    )

    starter_patterns: List[str] = []
    transition_starter_hits = 0
    for s in sentences:
        stoks = [t.lower() for t in WORD_TOKEN_RE.findall(s)]
        if stoks:
            starter_patterns.append(" ".join(stoks[:2]))
            if stoks[0] in TRANSITION_STARTERS:
                transition_starter_hits += 1
    if len(starter_patterns) >= 3:
        starter_dup_rate = 1.0 - (len(set(starter_patterns)) / len(starter_patterns))
        trans_rate = transition_starter_hits / len(starter_patterns)
        starter_uniformity = _clamp01(starter_dup_rate * 1.4 + trans_rate * 1.2)
    else:
        starter_uniformity = 0.25

    punct_regularity = _clamp01((2.2 - punct_entropy) / 1.8) if punct_entropy > 0 else 0.5
    structural_regularity = _clamp01(
        0.45 * _clamp01(ngram_rep_rate * 3.2)
        + 0.35 * starter_uniformity
        + 0.20 * punct_regularity
    )

    # 5. Excess LLM academic lexical & discourse marker density (per 1,000 words)
    single_hits = sum(1 for t in lower_tokens if t in LLM_SINGLE_WORD_MARKERS)
    raw_low = raw_text.lower()
    phrase_hits = sum(raw_low.count(p) for p in LLM_PHRASE_MARKERS)
    marker_per_1k = ((single_hits + 1.5 * phrase_hits) / max(n, 1)) * 1000.0
    discourse_signal = _clamp01(marker_per_1k / 18.0)

    composite = _clamp01(
        0.25 * lz_predictability
        + 0.25 * sentence_uniformity
        + 0.20 * entropy_predictability
        + 0.15 * discourse_signal
        + 0.15 * structural_regularity
    )
    score = round(composite, 4)
    pct = round(composite * 100.0, 2)

    return {
        "ai_predictability_score": score,
        "ai_predictability_pct": pct,
        "ai_predictability_band": _classify_ai_band(score),
        "shannon_token_entropy": round(shannon_h, 4),
        "normalized_token_entropy": round(norm_h, 4),
        "char_entropy": char_entropy,
        "bigram_conditional_entropy": round(cond_h, 4),
        "trigram_conditional_entropy": trigram_cond_h,
        "sentence_entropy_std": sentence_entropy_std,
        "local_perplexity_proxy": local_ppl,
        "common_word_coverage_ratio": common_word_coverage,
        "word_rarity_ratio": word_rarity_ratio,
        "compression_ratio": round(comp_ratio, 4),
        "lz_predictability_index": round(lz_predictability, 4),
        "sentence_uniformity_score": round(sentence_uniformity, 4),
        "ngram_repetition_rate": round(ngram_rep_rate, 4),
        "trigram_repetition_rate": round(trigram_rep_rate, 4),
        "sentence_starter_uniformity": round(starter_uniformity, 4),
        "discourse_marker_per_1k": round(marker_per_1k, 2),
        "scoring_method": AI_SCORING_METHOD,
        "component_scores": {
            "lz_predictability": round(lz_predictability, 4),
            "sentence_uniformity": round(sentence_uniformity, 4),
            "entropy_predictability": round(entropy_predictability, 4),
            "discourse_marker_signal": round(discourse_signal, 4),
            "structural_regularity": round(structural_regularity, 4),
        },
    }


def _extract_from_text_and_doc(raw: str, spacy_doc: Any = None) -> Dict[str, Any]:
    tokens = WORD_TOKEN_RE.findall(raw)
    lower_tokens = [t.lower() for t in tokens]
    word_count = len(tokens)
    char_count = len(raw)

    # Paragraphs
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", raw.strip()) if p.strip()]
    paragraph_count = max(len(paragraphs), 1 if word_count > 0 else 0)
    avg_paragraph_words = round(word_count / paragraph_count, 4) if paragraph_count > 0 else 0.0

    pos_counts: Counter[str] = Counter()
    pos_sequence: List[str] = []
    dep_counts: Counter[str] = Counter()
    dep_distances: List[int] = []
    tree_depths: List[int] = []
    sent_max_depths: List[int] = []
    sentences: List[str] = []
    passive_sentences = 0
    relcl_count = 0
    advcl_count = 0
    prep_count = 0
    left_branch_links = 0
    total_dir_links = 0
    noun_chunk_lens: List[int] = []

    if spacy_doc is not None and spacy_doc.has_annotation("DEP") and spacy_doc.has_annotation("POS"):
        for sent in spacy_doc.sents:
            stxt = sent.text.strip()
            if not stxt:
                continue
            sentences.append(stxt)
            has_passive = False
            s_max_d = 0
            for token in sent:
                if token.is_space:
                    continue
                ptag = token.pos_ or "X"
                pos_counts[ptag] += 1
                pos_sequence.append(ptag)
                if token.dep_:
                    dep_counts[token.dep_] += 1
                    dist = abs(token.i - token.head.i)
                    dep_distances.append(dist)
                    d = _token_tree_depth(token)
                    tree_depths.append(d)
                    if d > s_max_d:
                        s_max_d = d
                    if token.dep_ in {"nsubjpass", "auxpass", "csubjpass"}:
                        has_passive = True
                    if token.dep_ in {"relcl", "acl"}:
                        relcl_count += 1
                    elif token.dep_ == "advcl":
                        advcl_count += 1
                    elif token.dep_ == "prep":
                        prep_count += 1
                    if token.head is not token:
                        total_dir_links += 1
                        if token.i < token.head.i:
                            left_branch_links += 1
            if has_passive:
                passive_sentences += 1
            sent_max_depths.append(s_max_d)
        try:
            for nc in spacy_doc.noun_chunks:
                noun_chunk_lens.append(len([t for t in nc if not t.is_space and not t.is_punct]))
        except Exception:
            pass
    else:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw.strip()) if s.strip()]
        for tok in tokens:
            ptag = _heuristic_pos_tag(tok)
            pos_counts[ptag] += 1
            pos_sequence.append(ptag)
        for tok in lower_tokens:
            if tok in SUBORDINATORS:
                dep_counts["mark_or_subord"] += 1
            elif tok in {"and", "or", "but"}:
                dep_counts["cc"] += 1
        # Heuristic passive voice detection when spaCy parser unavailable
        for s in sentences:
            if re.search(r"\b(?:is|are|was|were|been|being|be)\s+\w+(?:ed|en)\b", s, re.IGNORECASE):
                passive_sentences += 1

    # Dimension 1: Sentence length distribution & higher moments
    sent_token_lists = [[t.lower() for t in WORD_TOKEN_RE.findall(s)] for s in sentences]
    sent_token_lists = [tl for tl in sent_token_lists if tl]
    sent_lengths = [len(tl) for tl in sent_token_lists]
    sentence_count = max(len(sent_lengths), 1 if word_count > 0 else 0)
    avg_sentence_length = round(sum(sent_lengths) / sentence_count, 4) if sentence_count > 0 else 0.0
    sentence_length_variance = (
        round(statistics.pvariance(sent_lengths), 4) if len(sent_lengths) >= 2 else 0.0
    )
    sent_std = math.sqrt(sentence_length_variance)
    sorted_sl = sorted(float(x) for x in sent_lengths)
    sent_len_median = round(_quantile(sorted_sl, 0.5), 4) if sorted_sl else 0.0
    sent_len_min = int(sorted_sl[0]) if sorted_sl else 0
    sent_len_max = int(sorted_sl[-1]) if sorted_sl else 0
    sent_len_iqr = round(_quantile(sorted_sl, 0.75) - _quantile(sorted_sl, 0.25), 4) if len(sorted_sl) >= 2 else 0.0

    if len(sent_lengths) >= 3 and sent_std > 1e-9:
        m3 = sum(((x - avg_sentence_length) ** 3) for x in sent_lengths) / len(sent_lengths)
        m4 = sum(((x - avg_sentence_length) ** 4) for x in sent_lengths) / len(sent_lengths)
        sent_skew = round(m3 / (sent_std ** 3), 4)
        sent_kurt = round((m4 / (sent_std ** 4)) - 3.0, 4)  # Excess kurtosis
    else:
        sent_skew = 0.0
        sent_kurt = 0.0

    short_sent_ratio = round(sum(1 for x in sent_lengths if x < 12) / sentence_count, 4) if sentence_count > 0 else 0.0
    long_sent_ratio = round(sum(1 for x in sent_lengths if x > 30) / sentence_count, 4) if sentence_count > 0 else 0.0

    burstiness_index = (
        round((sent_std - avg_sentence_length) / (sent_std + avg_sentence_length), 4)
        if (sent_std + avg_sentence_length) > 0
        else 0.0
    )
    burstiness_cv = round(sent_std / avg_sentence_length, 4) if avg_sentence_length > 0 else 0.0
    burstiness_fano = round(sentence_length_variance / avg_sentence_length, 4) if avg_sentence_length > 0 else 0.0

    # Rolling 10-sentence window burstiness volatility CV
    if len(sent_lengths) >= 12:
        win_stds: List[float] = []
        win_sz = 10
        for i in range(0, len(sent_lengths) - win_sz + 1, 5):
            seg = sent_lengths[i : i + win_sz]
            win_stds.append(math.sqrt(statistics.pvariance(seg)))
        if len(win_stds) >= 2 and statistics.fmean(win_stds) > 1e-6:
            burstiness_rolling_std_cv = round(math.sqrt(statistics.pvariance(win_stds)) / statistics.fmean(win_stds), 4)
        else:
            burstiness_rolling_std_cv = 0.0
    else:
        burstiness_rolling_std_cv = 0.0

    # Paragraph-length burstiness CV
    para_word_lens = [len(WORD_TOKEN_RE.findall(p)) for p in paragraphs]
    para_word_lens = [pw for pw in para_word_lens if pw > 0]
    if len(para_word_lens) >= 2 and statistics.fmean(para_word_lens) > 1e-6:
        paragraph_length_cv = round(math.sqrt(statistics.pvariance(para_word_lens)) / statistics.fmean(para_word_lens), 4)
    else:
        paragraph_length_cv = 0.0

    # Gini inequality of sentence lengths in [0, 1]
    if len(sorted_sl) >= 2 and sum(sorted_sl) > 0:
        n_sl = len(sorted_sl)
        weighted_sum = sum((idx + 1) * val for idx, val in enumerate(sorted_sl))
        sentence_length_gini = round(
            max(0.0, min(1.0, (2.0 * weighted_sum) / (n_sl * sum(sorted_sl)) - (n_sl + 1.0) / n_sl)),
            4,
        )
    else:
        sentence_length_gini = 0.0

    if len(sent_lengths) >= 2:
        adj_diffs = [abs(sent_lengths[i + 1] - sent_lengths[i]) for i in range(len(sent_lengths) - 1)]
        adj_sent_diff_mean = round(sum(adj_diffs) / len(adj_diffs), 4)
    else:
        adj_sent_diff_mean = 0.0

    # Dimension 2: Word morphology & syllable complexity
    word_lens = [len(t) for t in tokens]
    avg_word_length = round(sum(word_lens) / word_count, 4) if word_count > 0 else 0.0
    word_length_std = round(math.sqrt(statistics.pvariance(word_lens)), 4) if len(word_lens) >= 2 else 0.0
    syllable_counts = [_count_syllables(t) for t in tokens]
    total_syllables = sum(syllable_counts)
    mono_words = sum(1 for sc in syllable_counts if sc == 1)
    complex_words = sum(1 for sc in syllable_counts if sc >= 3)
    avg_syllables_per_word = round(total_syllables / word_count, 4) if word_count > 0 else 0.0
    monosyllabic_ratio = round(mono_words / word_count, 4) if word_count > 0 else 0.0
    complex_word_ratio = round(complex_words / word_count, 4) if word_count > 0 else 0.0
    long_word_ratio = round(sum(1 for wl in word_lens if wl >= 7) / word_count, 4) if word_count > 0 else 0.0
    very_long_word_ratio = round(sum(1 for wl in word_lens if wl >= 10) / word_count, 4) if word_count > 0 else 0.0
    uppercase_word_ratio = round(sum(1 for t in tokens if len(t) >= 2 and t.isupper()) / word_count, 4) if word_count > 0 else 0.0
    digit_token_ratio = round(sum(1 for t in tokens if any(ch.isdigit() for ch in t)) / word_count, 4) if word_count > 0 else 0.0
    hyphenated_word_ratio = round(len(re.findall(r"\b[A-Za-z]+-[A-Za-z]+\b", raw)) / word_count, 4) if word_count > 0 else 0.0
    contraction_per_1k = round((len(CONTRACTION_RE.findall(raw)) / max(word_count, 1)) * 1000.0, 2)

    # Dimension 3: Lexical diversity / vocabulary richness
    vocab_counts = Counter(lower_tokens)
    vocab_size = len(vocab_counts)
    ttr = round(vocab_size / word_count, 4) if word_count > 0 else 0.0
    mattr = _compute_mattr(lower_tokens, window=50)
    mtld = _compute_mtld(lower_tokens, threshold=0.72)
    guiraud_r = round(vocab_size / math.sqrt(word_count), 4) if word_count > 0 else 0.0
    carroll_cttr = round(vocab_size / math.sqrt(2.0 * word_count), 4) if word_count > 0 else 0.0
    if word_count > 1 and vocab_size > 1:
        log_n = math.log(word_count)
        log_v = math.log(vocab_size)
        herdan_c = round(log_v / log_n, 4)
        maas_a2 = round((log_n - log_v) / (log_n * log_n), 5)
    else:
        herdan_c = 0.0
        maas_a2 = 0.0

    hapax_count = sum(1 for c in vocab_counts.values() if c == 1)
    dis_legomena_count = sum(1 for c in vocab_counts.values() if c == 2)
    hapax_ratio = round(hapax_count / word_count, 4) if word_count > 0 else 0.0
    dis_legomena_ratio = round(dis_legomena_count / word_count, 4) if word_count > 0 else 0.0
    sichel_s = round(dis_legomena_count / vocab_size, 4) if vocab_size > 0 else 0.0
    if word_count > 1 and vocab_size > 0 and hapax_count < vocab_size:
        honores_r = round((100.0 * math.log(word_count)) / (1.0 - (hapax_count / vocab_size)), 4)
    else:
        honores_r = 0.0
    freq_spectrum = Counter(vocab_counts.values())
    m2 = sum((m * m) * vm for m, vm in freq_spectrum.items())
    yules_k = round(10000.0 * (m2 - word_count) / (word_count * word_count), 4) if word_count > 0 else 0.0
    simpsons_d = (
        round(sum(c * (c - 1) for c in vocab_counts.values()) / (word_count * (word_count - 1)), 6)
        if word_count > 1
        else 0.0
    )

    # Dimension 4: Function words, formality & academic voice
    fw_counts = Counter(t for t in lower_tokens if t in FUNCTION_WORDS)
    fw_total = sum(fw_counts.values())
    function_word_ratio = round(fw_total / word_count, 4) if word_count > 0 else 0.0

    total_pos = max(sum(pos_counts.values()), 1)
    pos_distribution = {k: round(v / total_pos, 4) for k, v in pos_counts.most_common(15)}
    pos_noun_ratio = round((pos_counts.get("NOUN", 0) + pos_counts.get("PROPN", 0)) / total_pos, 4)
    pos_propn_ratio = round(pos_counts.get("PROPN", 0) / total_pos, 4)
    pos_verb_ratio = round((pos_counts.get("VERB", 0) + pos_counts.get("AUX", 0)) / total_pos, 4)
    pos_aux_ratio = round(pos_counts.get("AUX", 0) / total_pos, 4)
    pos_adj_ratio = round(pos_counts.get("ADJ", 0) / total_pos, 4)
    pos_adv_ratio = round(pos_counts.get("ADV", 0) / total_pos, 4)
    pos_pron_ratio = round(pos_counts.get("PRON", 0) / total_pos, 4)
    pos_adp_ratio = round(pos_counts.get("ADP", 0) / total_pos, 4)
    pos_det_ratio = round(pos_counts.get("DET", 0) / total_pos, 4)
    pos_cconj_ratio = round(pos_counts.get("CCONJ", 0) / total_pos, 4)
    pos_sconj_ratio = round(pos_counts.get("SCONJ", 0) / total_pos, 4)
    pos_num_ratio = round(pos_counts.get("NUM", 0) / total_pos, 4)
    pos_intj_ratio = pos_counts.get("INTJ", 0) / total_pos
    lexical_density = round(
        (pos_counts.get("NOUN", 0) + pos_counts.get("PROPN", 0) + pos_counts.get("VERB", 0) + pos_counts.get("ADJ", 0) + pos_counts.get("ADV", 0)) / total_pos,
        4,
    )
    content_to_function_ratio = round(lexical_density / max(function_word_ratio, 1e-4), 4) if word_count > 0 else 0.0

    # Heylighen & Dewaele (1999) Formality F-score (0–100 scale)
    # F = (noun% + adj% + prep% + art% - pron% - verb% - adv% - interj% + 100) / 2
    article_pct = (sum(1 for t in lower_tokens if t in ARTICLES) / max(word_count, 1)) * 100.0
    heylighen_f = round(
        (
            (pos_noun_ratio * 100.0)
            + (pos_adj_ratio * 100.0)
            + (pos_adp_ratio * 100.0)
            + article_pct
            - (pos_pron_ratio * 100.0)
            - (pos_verb_ratio * 100.0)
            - (pos_adv_ratio * 100.0)
            - (pos_intj_ratio * 100.0)
            + 100.0
        )
        / 2.0,
        2,
    )
    nominalization_ratio = (
        round(sum(1 for t in lower_tokens if len(t) >= 6 and t.endswith(NOMINALIZATION_SUFFIXES)) / word_count, 4)
        if word_count > 0
        else 0.0
    )
    awl_ratio = (
        round(sum(1 for t in lower_tokens if t in ACADEMIC_WORD_LIST) / word_count, 4)
        if word_count > 0
        else 0.0
    )
    first_person_per_1k = round((sum(1 for t in lower_tokens if t in FIRST_PERSON_PRONOUNS) / max(word_count, 1)) * 1000.0, 2)
    second_person_per_1k = round((sum(1 for t in lower_tokens if t in SECOND_PERSON_PRONOUNS) / max(word_count, 1)) * 1000.0, 2)
    third_person_per_1k = round((sum(1 for t in lower_tokens if t in THIRD_PERSON_PRONOUNS) / max(word_count, 1)) * 1000.0, 2)
    demonstrative_ratio = round(sum(1 for t in lower_tokens if t in DEMONSTRATIVES) / max(word_count, 1), 4)
    article_ratio = round(sum(1 for t in lower_tokens if t in ARTICLES) / max(word_count, 1), 4)
    modal_verb_per_1k = round((sum(1 for t in lower_tokens if t in MODAL_VERBS) / max(word_count, 1)) * 1000.0, 2)

    # Dimension 5: Punctuation frequency & entropy
    punct_counts = {p: raw.count(p) for p in PUNCT_MARKS}
    total_punct = sum(punct_counts.values())
    denom_100 = max(word_count, 1)
    punct_per_100_words = round((total_punct / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    comma_per_100_words = round((punct_counts[","] / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    semicolon_per_100_words = round((punct_counts[";"] / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    colon_per_100_words = round((punct_counts[":"] / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    dash_count = punct_counts["-"] + raw.count("—") + raw.count("–")
    dash_per_100_words = round((dash_count / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    paren_per_100_words = round(((punct_counts["("] + punct_counts[")"]) / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    question_per_100_words = round((punct_counts["?"] / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    exclam_per_100_words = round((punct_counts["!"] / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    quote_count = punct_counts['"'] + punct_counts["'"] + raw.count("“") + raw.count("”")
    quote_per_100_words = round((quote_count / denom_100) * 100.0, 4) if word_count > 0 else 0.0
    punct_entropy = _shannon_entropy_from_counts(Counter({k: v for k, v in punct_counts.items() if v > 0}))

    # POS & POS-bigram entropy
    pos_entropy = _shannon_entropy_from_counts(pos_counts)
    pos_bigrams = Counter(f"{pos_sequence[i]}_{pos_sequence[i + 1]}" for i in range(max(0, len(pos_sequence) - 1)))
    pos_bigram_entropy = _shannon_entropy_from_counts(pos_bigrams)

    # Dimension 6: Syntactic complexity & parse tree metrics
    total_dep = max(sum(dep_counts.values()), 1)
    dependency_distribution = {k: round(v / total_dep, 4) for k, v in dep_counts.most_common(15)}
    subord_count = sum(1 for t in lower_tokens if t in SUBORDINATORS)
    subord_per_sent = round(subord_count / max(sentence_count, 1), 4)
    mean_dep_dist = round(sum(dep_distances) / len(dep_distances), 4) if dep_distances else None
    max_dep_dist = max(dep_distances) if dep_distances else 0
    dep_dist_std = round(math.sqrt(statistics.pvariance(dep_distances)), 4) if len(dep_distances) >= 2 else 0.0
    mean_tree_depth = round(sum(tree_depths) / len(tree_depths), 4) if tree_depths else 0.0
    max_tree_depth = max(sent_max_depths) if sent_max_depths else 0
    relcl_per_sent = round(relcl_count / max(sentence_count, 1), 4)
    advcl_per_sent = round(advcl_count / max(sentence_count, 1), 4)
    prep_per_sent = round(prep_count / max(sentence_count, 1), 4)
    passive_voice_ratio = round(passive_sentences / max(sentence_count, 1), 4)
    noun_chunk_avg_len = round(sum(noun_chunk_lens) / len(noun_chunk_lens), 4) if noun_chunk_lens else 0.0
    left_branching_ratio = round(left_branch_links / max(total_dir_links, 1), 4) if total_dir_links > 0 else 0.0

    # Dimension 7: Readability indices (6 standard formulas)
    alnum_chars = sum(1 for c in raw if c.isalnum())
    if word_count > 0 and sentence_count > 0:
        wps = word_count / sentence_count
        spw = total_syllables / word_count
        flesch_ease = round(206.835 - 1.015 * wps - 84.6 * spw, 2)
        fk_grade = round(0.39 * wps + 11.8 * spw - 15.59, 2)
        ari = round(4.71 * (alnum_chars / word_count) + 0.5 * wps - 21.43, 2)
        gunning_fog = round(0.4 * (wps + 100.0 * (complex_words / word_count)), 2)
        smog_index = round(1.0430 * math.sqrt(complex_words * (30.0 / max(sentence_count, 1))) + 3.1291, 2)
        l_per_100 = (alnum_chars / word_count) * 100.0
        s_per_100 = (sentence_count / word_count) * 100.0
        coleman_liau = round(0.0588 * l_per_100 - 0.296 * s_per_100 - 15.8, 2)
    else:
        flesch_ease = fk_grade = ari = gunning_fog = smog_index = coleman_liau = 0.0

    # Dimension 8b: Academic discourse stance, transitions, local cohesion & citations
    raw_low = raw.lower()
    hedging_per_1k = round((sum(1 for t in lower_tokens if t in HEDGING_WORDS) / max(word_count, 1)) * 1000.0, 2)
    booster_per_1k = round((sum(1 for t in lower_tokens if t in BOOSTER_WORDS) / max(word_count, 1)) * 1000.0, 2)
    additive_hits = sum(1 for t in lower_tokens if t in ADDITIVE_TRANSITIONS) + sum(raw_low.count(p) for p in ADDITIVE_PHRASES)
    adversative_hits = sum(1 for t in lower_tokens if t in ADVERSATIVE_TRANSITIONS) + sum(raw_low.count(p) for p in ADVERSATIVE_PHRASES)
    causal_hits = sum(1 for t in lower_tokens if t in CAUSAL_TRANSITIONS) + sum(raw_low.count(p) for p in CAUSAL_PHRASES)
    temporal_hits = sum(1 for t in lower_tokens if t in TEMPORAL_SEQ_TRANSITIONS) + sum(raw_low.count(p) for p in TEMPORAL_SEQ_PHRASES)
    additive_per_1k = round((additive_hits / max(word_count, 1)) * 1000.0, 2)
    adversative_per_1k = round((adversative_hits / max(word_count, 1)) * 1000.0, 2)
    causal_per_1k = round((causal_hits / max(word_count, 1)) * 1000.0, 2)
    temporal_per_1k = round((temporal_hits / max(word_count, 1)) * 1000.0, 2)

    # Adjacent sentence content-word Jaccard overlap (local lexical cohesion)
    if len(sent_token_lists) >= 2:
        content_sets = [{t for t in tl if t not in FUNCTION_WORDS and len(t) > 2} for tl in sent_token_lists]
        overlaps: List[float] = []
        for i in range(len(content_sets) - 1):
            a, b = content_sets[i], content_sets[i + 1]
            union = a | b
            overlaps.append(len(a & b) / len(union) if union else 0.0)
        adj_sent_overlap = round(sum(overlaps) / len(overlaps), 4) if overlaps else 0.0
    else:
        adj_sent_overlap = 0.0

    citation_hits = len(IN_TEXT_CITATION_RE.findall(raw))
    citation_per_1k = round((citation_hits / max(word_count, 1)) * 1000.0, 2)

    # Dimension 10: Kenyan / Commonwealth Academic Writing & L2-ESL Stylometric Markers
    brit_hits = sum(
        1 for t in lower_tokens
        if t in BRITISH_SPELLING_WORDS or (len(t) >= 6 and bool(BRITISH_SUFFIX_RE.match(t)))
    )
    ke_british_per_1k = round((brit_hits / max(word_count, 1)) * 1000.0, 2)
    ke_formulaic_hits = sum(raw_low.count(ph) for ph in KENYAN_FORMULAIC_THESIS_PHRASES)
    ke_formulaic_per_1k = round((ke_formulaic_hits / max(word_count, 1)) * 1000.0, 2)
    ke_disc_conn_total_per_1k = round(additive_per_1k + adversative_per_1k + causal_per_1k + temporal_per_1k, 2)
    disc_starter_hits = sum(1 for tl in sent_token_lists if tl and tl[0] in TRANSITION_STARTERS)
    ke_discourse_starter_ratio = round(disc_starter_hits / max(sentence_count, 1), 4)

    # Local lexical recycling across adjacent 50-word windows (L2 synonym-avoidance / repetition index)
    if word_count >= 100:
        block_sz = 50
        blocks = [
            {t for t in lower_tokens[i : i + block_sz] if t not in FUNCTION_WORDS and len(t) > 2}
            for i in range(0, word_count - block_sz + 1, block_sz)
        ]
        blk_overlaps: List[float] = []
        for i in range(len(blocks) - 1):
            a, b = blocks[i], blocks[i + 1]
            u = a | b
            blk_overlaps.append(len(a & b) / len(u) if u else 0.0)
        ke_lexical_rep_window = round(sum(blk_overlaps) / len(blk_overlaps), 4) if blk_overlaps else 0.0
    else:
        ke_lexical_rep_window = adj_sent_overlap

    noun_total_cnt = max(pos_counts.get("NOUN", 0) + pos_counts.get("PROPN", 0), 1)
    article_total_cnt = sum(1 for t in lower_tokens if t in ARTICLES)
    ke_article_to_noun_ratio = round(article_total_cnt / noun_total_cnt, 4) if word_count > 0 else 0.0
    ke_preposition_density = pos_adp_ratio
    est_clauses_total = max(sentence_count * (1.0 + subord_per_sent), 1.0)
    ke_mean_clause_len = round(word_count / est_clauses_total, 4) if word_count > 0 else 0.0

    # N-gram distributions (top bigrams & trigrams)
    bigrams = Counter(" ".join(lower_tokens[i : i + 2]) for i in range(max(0, word_count - 1)))
    trigrams = Counter(" ".join(lower_tokens[i : i + 3]) for i in range(max(0, word_count - 2)))

    # Dimension 9: Statistical predictability & information-theoretic profile
    ai_profile = compute_ai_predictability(
        raw,
        lower_tokens,
        sentences,
        burstiness_cv=burstiness_cv,
        punct_entropy=punct_entropy,
        mattr=mattr,
    )

    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "word_count": word_count,
        "sentence_count": sentence_count,
        "char_count": char_count,
        "paragraph_count": paragraph_count,
        "avg_paragraph_words": avg_paragraph_words,
        "avg_sentence_length": avg_sentence_length,
        "sentence_length_std": round(sent_std, 4),
        "sentence_length_variance": sentence_length_variance,
        "sentence_length_distribution": {
            "median": sent_len_median,
            "min": sent_len_min,
            "max": sent_len_max,
            "iqr": sent_len_iqr,
            "skewness": sent_skew,
            "kurtosis": sent_kurt,
            "short_ratio": short_sent_ratio,
            "long_ratio": long_sent_ratio,
            "adjacent_diff_mean": adj_sent_diff_mean,
        },
        "avg_word_length": avg_word_length,
        "word_length_std": word_length_std,
        "avg_syllables_per_word": avg_syllables_per_word,
        "monosyllabic_word_ratio": monosyllabic_ratio,
        "complex_word_ratio": complex_word_ratio,
        "word_morphology": {
            "long_word_ratio": long_word_ratio,
            "very_long_word_ratio": very_long_word_ratio,
            "uppercase_word_ratio": uppercase_word_ratio,
            "digit_token_ratio": digit_token_ratio,
            "hyphenated_word_ratio": hyphenated_word_ratio,
            "contraction_per_1k": contraction_per_1k,
        },
        "type_token_ratio": ttr,
        "mattr": mattr,
        "mtld": mtld,
        "lexical_density": lexical_density,
        "lexical_diversity": {
            "guiraud_r": guiraud_r,
            "carroll_cttr": carroll_cttr,
            "herdan_c": herdan_c,
            "maas_a2": maas_a2,
            "yules_k": yules_k,
            "simpsons_d": simpsons_d,
            "sichel_s": sichel_s,
            "mtld": mtld,
        },
        "register_formality": {
            "content_to_function_ratio": content_to_function_ratio,
            "heylighen_formality_f": heylighen_f,
            "nominalization_ratio": nominalization_ratio,
            "academic_word_list_ratio": awl_ratio,
            "first_person_pronoun_per_1k": first_person_per_1k,
            "second_person_pronoun_per_1k": second_person_per_1k,
            "third_person_pronoun_per_1k": third_person_per_1k,
            "demonstrative_ratio": demonstrative_ratio,
            "article_ratio": article_ratio,
            "modal_verb_per_1k": modal_verb_per_1k,
        },
        "punctuation_frequency": {
            "per_100_words": punct_per_100_words,
            "comma_per_100_words": comma_per_100_words,
            "semicolon_per_100_words": semicolon_per_100_words,
            "colon_per_100_words": colon_per_100_words,
            "dash_per_100_words": dash_per_100_words,
            "parenthesis_per_100_words": paren_per_100_words,
            "question_per_100_words": question_per_100_words,
            "exclamation_per_100_words": exclam_per_100_words,
            "quote_per_100_words": quote_per_100_words,
            "total": total_punct,
            "counts": punct_counts,
        },
        "punctuation_entropy": punct_entropy,
        "vocabulary_richness": {
            "vocab_size": vocab_size,
            "honores_r": honores_r,
        },
        "hapax_legomena": {
            "count": hapax_count,
            "ratio": hapax_ratio,
            "dis_legomena_count": dis_legomena_count,
            "dis_legomena_ratio": dis_legomena_ratio,
        },
        "pos_ratios": {
            "noun": pos_noun_ratio,
            "propn": pos_propn_ratio,
            "verb": pos_verb_ratio,
            "aux": pos_aux_ratio,
            "adj": pos_adj_ratio,
            "adv": pos_adv_ratio,
            "pron": pos_pron_ratio,
            "adp": pos_adp_ratio,
            "det": pos_det_ratio,
            "cconj": pos_cconj_ratio,
            "sconj": pos_sconj_ratio,
            "num": pos_num_ratio,
            "pos_entropy": pos_entropy,
            "pos_bigram_entropy": pos_bigram_entropy,
        },
        "pos_distribution": pos_distribution,
        "dependency_distribution": dependency_distribution,
        "syntactic_complexity": {
            "subordinators_per_sentence": subord_per_sent,
            "mean_dependency_distance": mean_dep_dist,
            "max_dependency_distance": max_dep_dist,
            "dependency_distance_std": dep_dist_std,
            "mean_parse_tree_depth": mean_tree_depth,
            "max_parse_tree_depth": max_tree_depth,
            "clauses_per_sentence_estimate": round(1.0 + subord_per_sent, 4),
            "relative_clause_per_sentence": relcl_per_sent,
            "adv_clause_per_sentence": advcl_per_sent,
            "prep_phrase_per_sentence": prep_per_sent,
            "passive_voice_ratio": passive_voice_ratio,
            "noun_chunk_avg_length": noun_chunk_avg_len,
            "left_branching_ratio": left_branching_ratio,
        },
        "sentence_length_burstiness": {
            "burstiness_index": burstiness_index,
            "coefficient_of_variation": burstiness_cv,
            "fano_factor": burstiness_fano,
            "rolling_std_cv": burstiness_rolling_std_cv,
            "paragraph_length_cv": paragraph_length_cv,
            "sentence_length_gini": sentence_length_gini,
            "adjacent_sent_len_diff_mean": adj_sent_diff_mean,
        },
        "readability_scores": {
            "flesch_reading_ease": flesch_ease,
            "flesch_kincaid_grade": fk_grade,
            "automated_readability_index": ari,
            "gunning_fog": gunning_fog,
            "smog_index": smog_index,
            "coleman_liau_index": coleman_liau,
        },
        "discourse_profile": {
            "hedging_per_1k": hedging_per_1k,
            "booster_per_1k": booster_per_1k,
            "additive_transition_per_1k": additive_per_1k,
            "adversative_transition_per_1k": adversative_per_1k,
            "causal_transition_per_1k": causal_per_1k,
            "temporal_transition_per_1k": temporal_per_1k,
            "adjacent_sent_lexical_overlap": adj_sent_overlap,
            "in_text_citation_per_1k": citation_per_1k,
        },
        "function_word_frequency": {
            "ratio": function_word_ratio,
            "top_function_words": dict(fw_counts.most_common(15)),
        },
        "ngram_distributions": {
            "top_bigrams": dict(bigrams.most_common(10)),
            "top_trigrams": dict(trigrams.most_common(10)),
        },
        "ai_predictability": ai_profile,
        "kenyan_academic_l2": {
            "british_spelling_per_1k": ke_british_per_1k,
            "formulaic_thesis_phrases_per_1k": ke_formulaic_per_1k,
            "discourse_connective_total_per_1k": ke_disc_conn_total_per_1k,
            "discourse_starter_ratio": ke_discourse_starter_ratio,
            "lexical_repetition_window_ratio": ke_lexical_rep_window,
            "article_to_noun_ratio": ke_article_to_noun_ratio,
            "preposition_density": ke_preposition_density,
            "mean_clause_length_words": ke_mean_clause_len,
        },
        "extractor_metadata": {
            **_SPACY_INFO,
            "python_version": platform.python_version(),
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "total_flat_features": len(STYLOMETRIC_AI_CSV_COLUMNS),
        },
    }


def extract_linguistic_features(
    text: str,
    *,
    use_spacy: bool = True,
    spacy_char_cap: int = 60000,
) -> Dict[str, Any]:
    """Compute all 130+ stylometric, linguistic, Kenyan/L2 academic & information-theoretic features
    without modifying the original text. Records library and model versions.
    Full-text lexical, length, burstiness, entropy & Kenyan/L2 features always run on the ENTIRE text;
    spaCy dependency parsing uses a representative body window (`spacy_char_cap`) for fast throughput."""
    raw = text or ""
    spacy_doc = None
    if use_spacy:
        nlp = _load_spacy()
        if nlp is not None and "parser" in nlp.pipe_names and "tagger" in nlp.pipe_names:
            spacy_doc = nlp(raw[:spacy_char_cap])
    return _extract_from_text_and_doc(raw, spacy_doc)


def extract_linguistic_features_batch(
    texts: Sequence[str],
    batch_size: int = 64,
    *,
    use_spacy: bool = True,
    spacy_char_cap: int = 60000,
) -> List[Dict[str, Any]]:
    """Fast batched stylometric & linguistic extraction via spaCy nlp.pipe()."""
    if not texts:
        return []
    raw_list = [t or "" for t in texts]
    if use_spacy:
        nlp = _load_spacy()
        if nlp is not None and "parser" in nlp.pipe_names and "tagger" in nlp.pipe_names:
            capped = [t[:spacy_char_cap] for t in raw_list]
            results: List[Dict[str, Any]] = []
            for raw, doc in zip(raw_list, nlp.pipe(capped, batch_size=batch_size)):
                results.append(_extract_from_text_and_doc(raw, doc))
            return results
    return [_extract_from_text_and_doc(raw, None) for raw in raw_list]


def is_current_feature_schema(feats: Optional[Dict[str, Any]]) -> bool:
    return (
        isinstance(feats, dict)
        and feats.get("feature_schema_version") == FEATURE_SCHEMA_VERSION
        and isinstance(feats.get("register_formality"), dict)
        and isinstance(feats.get("discourse_profile"), dict)
        and isinstance(feats.get("ai_predictability"), dict)
        and isinstance(feats.get("kenyan_academic_l2"), dict)
        and "ai_predictability_score" in feats["ai_predictability"]
    )


def flatten_stylometric_and_ai_columns(feats: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Flatten nested stylometric, linguistic & information-theoretic features into
    cleanly named, flat tabular CSV columns (STYLOMETRIC_AI_CSV_COLUMNS)."""
    if not feats:
        return {col: "" for col in STYLOMETRIC_AI_CSV_COLUMNS}

    sdist = feats.get("sentence_length_distribution") or {}
    morph = feats.get("word_morphology") or {}
    lex = feats.get("lexical_diversity") or {}
    reg = feats.get("register_formality") or {}
    punct = feats.get("punctuation_frequency") or {}
    vocab = feats.get("vocabulary_richness") or {}
    hapax = feats.get("hapax_legomena") or {}
    syn = feats.get("syntactic_complexity") or {}
    burst = feats.get("sentence_length_burstiness") or {}
    read = feats.get("readability_scores") or {}
    fw = feats.get("function_word_frequency") or {}
    pos_r = feats.get("pos_ratios") or {}
    disc = feats.get("discourse_profile") or {}
    ai = feats.get("ai_predictability") or {}
    ke = feats.get("kenyan_academic_l2") or {}

    return {
        # Dimension 1: Length, Character & Sentence Distribution
        "stylo_word_count": feats.get("word_count", ""),
        "stylo_sentence_count": feats.get("sentence_count", ""),
        "stylo_char_count": feats.get("char_count", ""),
        "stylo_paragraph_count": feats.get("paragraph_count", ""),
        "stylo_avg_paragraph_words": feats.get("avg_paragraph_words", ""),
        "stylo_avg_sentence_length": feats.get("avg_sentence_length", ""),
        "stylo_sentence_length_std": feats.get("sentence_length_std", ""),
        "stylo_sentence_length_variance": feats.get("sentence_length_variance", ""),
        "stylo_sentence_length_median": sdist.get("median", ""),
        "stylo_sentence_length_min": sdist.get("min", ""),
        "stylo_sentence_length_max": sdist.get("max", ""),
        "stylo_sentence_length_iqr": sdist.get("iqr", ""),
        "stylo_sentence_length_skewness": sdist.get("skewness", ""),
        "stylo_sentence_length_kurtosis": sdist.get("kurtosis", ""),
        "stylo_short_sentence_ratio": sdist.get("short_ratio", ""),
        "stylo_long_sentence_ratio": sdist.get("long_ratio", ""),
        # Dimension 2: Word Morphology & Syllable Complexity
        "stylo_avg_word_length": feats.get("avg_word_length", ""),
        "stylo_word_length_std": feats.get("word_length_std", ""),
        "stylo_avg_syllables_per_word": feats.get("avg_syllables_per_word", ""),
        "stylo_monosyllabic_word_ratio": feats.get("monosyllabic_word_ratio", ""),
        "stylo_complex_word_ratio": feats.get("complex_word_ratio", ""),
        "stylo_long_word_ratio": morph.get("long_word_ratio", ""),
        "stylo_very_long_word_ratio": morph.get("very_long_word_ratio", ""),
        "stylo_uppercase_word_ratio": morph.get("uppercase_word_ratio", ""),
        "stylo_digit_token_ratio": morph.get("digit_token_ratio", ""),
        "stylo_hyphenated_word_ratio": morph.get("hyphenated_word_ratio", ""),
        "stylo_contraction_per_1k": morph.get("contraction_per_1k", ""),
        # Dimension 3: Lexical Richness & Length-Invariant Diversity
        "stylo_vocab_size": vocab.get("vocab_size", ""),
        "stylo_type_token_ratio": feats.get("type_token_ratio", ""),
        "stylo_mattr": feats.get("mattr", ""),
        "stylo_mtld": feats.get("mtld", lex.get("mtld", "")),
        "stylo_guiraud_r": lex.get("guiraud_r", ""),
        "stylo_carroll_cttr": lex.get("carroll_cttr", ""),
        "stylo_herdan_c": lex.get("herdan_c", ""),
        "stylo_maas_a2": lex.get("maas_a2", ""),
        "stylo_yules_k": lex.get("yules_k", ""),
        "stylo_simpsons_d": lex.get("simpsons_d", ""),
        "stylo_honores_r": vocab.get("honores_r", ""),
        "stylo_sichel_s": lex.get("sichel_s", ""),
        "stylo_hapax_count": hapax.get("count", ""),
        "stylo_hapax_ratio": hapax.get("ratio", ""),
        "stylo_dis_legomena_ratio": hapax.get("dis_legomena_ratio", ""),
        # Dimension 4: Function Words, Formality & Academic Voice
        "stylo_function_word_ratio": fw.get("ratio", ""),
        "stylo_lexical_density": feats.get("lexical_density", ""),
        "stylo_content_to_function_ratio": reg.get("content_to_function_ratio", ""),
        "stylo_heylighen_formality_f": reg.get("heylighen_formality_f", ""),
        "stylo_nominalization_ratio": reg.get("nominalization_ratio", ""),
        "stylo_academic_word_list_ratio": reg.get("academic_word_list_ratio", ""),
        "stylo_first_person_pronoun_per_1k": reg.get("first_person_pronoun_per_1k", ""),
        "stylo_second_person_pronoun_per_1k": reg.get("second_person_pronoun_per_1k", ""),
        "stylo_third_person_pronoun_per_1k": reg.get("third_person_pronoun_per_1k", ""),
        "stylo_demonstrative_ratio": reg.get("demonstrative_ratio", ""),
        "stylo_article_ratio": reg.get("article_ratio", ""),
        "stylo_modal_verb_per_1k": reg.get("modal_verb_per_1k", ""),
        # Dimension 5: Punctuation Profile & Rhythm
        "ling_punctuation_per_100_words": punct.get("per_100_words", ""),
        "ling_punctuation_entropy": feats.get("punctuation_entropy", ""),
        "ling_comma_per_100_words": punct.get("comma_per_100_words", ""),
        "ling_semicolon_per_100_words": punct.get("semicolon_per_100_words", ""),
        "ling_colon_per_100_words": punct.get("colon_per_100_words", ""),
        "ling_dash_per_100_words": punct.get("dash_per_100_words", ""),
        "ling_parenthesis_per_100_words": punct.get("parenthesis_per_100_words", ""),
        "ling_question_per_100_words": punct.get("question_per_100_words", ""),
        "ling_exclamation_per_100_words": punct.get("exclamation_per_100_words", ""),
        "ling_quote_per_100_words": punct.get("quote_per_100_words", ""),
        "ling_burstiness_index": burst.get("burstiness_index", ""),
        "ling_burstiness_cv": burst.get("coefficient_of_variation", ""),
        "ling_burstiness_fano_factor": burst.get("fano_factor", ""),
        "ling_burstiness_rolling_std_cv": burst.get("rolling_std_cv", ""),
        "ling_paragraph_length_cv": burst.get("paragraph_length_cv", ""),
        "ling_sentence_length_gini": burst.get("sentence_length_gini", ""),
        "ling_adjacent_sent_len_diff_mean": burst.get("adjacent_sent_len_diff_mean", sdist.get("adjacent_diff_mean", "")),
        # Dimension 6: Syntactic Complexity, Voice & Parse Trees
        "ling_subordinators_per_sentence": syn.get("subordinators_per_sentence", ""),
        "ling_mean_dependency_distance": syn.get("mean_dependency_distance") if syn.get("mean_dependency_distance") is not None else "",
        "ling_max_dependency_distance": syn.get("max_dependency_distance", ""),
        "ling_dependency_distance_std": syn.get("dependency_distance_std", ""),
        "ling_mean_parse_tree_depth": syn.get("mean_parse_tree_depth", ""),
        "ling_max_parse_tree_depth": syn.get("max_parse_tree_depth", ""),
        "ling_clauses_per_sentence_est": syn.get("clauses_per_sentence_estimate", ""),
        "ling_relative_clause_per_sentence": syn.get("relative_clause_per_sentence", ""),
        "ling_adv_clause_per_sentence": syn.get("adv_clause_per_sentence", ""),
        "ling_prep_phrase_per_sentence": syn.get("prep_phrase_per_sentence", ""),
        "ling_passive_voice_ratio": syn.get("passive_voice_ratio", ""),
        "ling_noun_chunk_avg_length": syn.get("noun_chunk_avg_length", ""),
        "ling_left_branching_ratio": syn.get("left_branching_ratio", ""),
        # Dimension 7: Readability Indices
        "ling_flesch_reading_ease": read.get("flesch_reading_ease", ""),
        "ling_flesch_kincaid_grade": read.get("flesch_kincaid_grade", ""),
        "ling_automated_readability_index": read.get("automated_readability_index", ""),
        "ling_gunning_fog": read.get("gunning_fog", ""),
        "ling_smog_index": read.get("smog_index", ""),
        "ling_coleman_liau_index": read.get("coleman_liau_index", ""),
        # Dimension 8: Fine-Grained POS & Syntactic Diversity
        "ling_pos_noun_ratio": pos_r.get("noun", ""),
        "ling_pos_propn_ratio": pos_r.get("propn", ""),
        "ling_pos_verb_ratio": pos_r.get("verb", ""),
        "ling_pos_aux_ratio": pos_r.get("aux", ""),
        "ling_pos_adj_ratio": pos_r.get("adj", ""),
        "ling_pos_adv_ratio": pos_r.get("adv", ""),
        "ling_pos_pron_ratio": pos_r.get("pron", ""),
        "ling_pos_adp_ratio": pos_r.get("adp", ""),
        "ling_pos_det_ratio": pos_r.get("det", ""),
        "ling_pos_cconj_ratio": pos_r.get("cconj", ""),
        "ling_pos_sconj_ratio": pos_r.get("sconj", ""),
        "ling_pos_num_ratio": pos_r.get("num", ""),
        "ling_pos_entropy": pos_r.get("pos_entropy", ""),
        "ling_pos_bigram_entropy": pos_r.get("pos_bigram_entropy", ""),
        # Dimension 8b: Discourse Stance, Transitions & Cohesion
        "ling_hedging_per_1k": disc.get("hedging_per_1k", ""),
        "ling_booster_per_1k": disc.get("booster_per_1k", ""),
        "ling_additive_transition_per_1k": disc.get("additive_transition_per_1k", ""),
        "ling_adversative_transition_per_1k": disc.get("adversative_transition_per_1k", ""),
        "ling_causal_transition_per_1k": disc.get("causal_transition_per_1k", ""),
        "ling_temporal_transition_per_1k": disc.get("temporal_transition_per_1k", ""),
        "ling_adjacent_sent_lexical_overlap": disc.get("adjacent_sent_lexical_overlap", ""),
        "ling_in_text_citation_per_1k": disc.get("in_text_citation_per_1k", ""),
        # Dimension 9: Information-Theoretic Predictability & Forensics
        "ai_predictability_score": ai.get("ai_predictability_score", ""),
        "ai_predictability_pct": ai.get("ai_predictability_pct", ""),
        "ai_predictability_band": ai.get("ai_predictability_band", ""),
        "ai_shannon_token_entropy": ai.get("shannon_token_entropy", ""),
        "ai_normalized_token_entropy": ai.get("normalized_token_entropy", ""),
        "ai_char_entropy": ai.get("char_entropy", ""),
        "ai_bigram_conditional_entropy": ai.get("bigram_conditional_entropy", ""),
        "ai_trigram_conditional_entropy": ai.get("trigram_conditional_entropy", ""),
        "ai_sentence_entropy_std": ai.get("sentence_entropy_std", ""),
        "ai_local_perplexity_proxy": ai.get("local_perplexity_proxy", ""),
        "ai_common_word_coverage_ratio": ai.get("common_word_coverage_ratio", ""),
        "ai_word_rarity_ratio": ai.get("word_rarity_ratio", ""),
        "ai_compression_ratio": ai.get("compression_ratio", ""),
        "ai_lz_predictability_index": ai.get("lz_predictability_index", ""),
        "ai_sentence_uniformity_score": ai.get("sentence_uniformity_score", ""),
        "ai_ngram_repetition_rate": ai.get("ngram_repetition_rate", ""),
        "ai_trigram_repetition_rate": ai.get("trigram_repetition_rate", ""),
        "ai_sentence_starter_uniformity": ai.get("sentence_starter_uniformity", ""),
        "ai_discourse_marker_per_1k": ai.get("discourse_marker_per_1k", ""),
        "ai_scoring_method": ai.get("scoring_method", ""),
        # Dimension 10: Kenyan / Commonwealth Academic Writing & L2-ESL Stylometric Markers
        "ke_british_spelling_per_1k": ke.get("british_spelling_per_1k", ""),
        "ke_formulaic_thesis_phrases_per_1k": ke.get("formulaic_thesis_phrases_per_1k", ""),
        "ke_discourse_connective_total_per_1k": ke.get("discourse_connective_total_per_1k", ""),
        "ke_discourse_starter_ratio": ke.get("discourse_starter_ratio", ""),
        "ke_lexical_repetition_window_ratio": ke.get("lexical_repetition_window_ratio", ""),
        "ke_article_to_noun_ratio": ke.get("article_to_noun_ratio", ""),
        "ke_preposition_density": ke.get("preposition_density", ""),
        "ke_mean_clause_length_words": ke.get("mean_clause_length_words", ""),
    }


def compute_false_positive_feature_comparison(
    rows: Sequence[Dict[str, Any]],
    *,
    group_key: str = "is_false_positive",
) -> List[Dict[str, Any]]:
    """Compare every numeric stylometric/linguistic feature between:
      - Group A (False Positives: pre-AI human excerpts flagged as AI by external detectors)
      - Group B (True Negatives: pre-AI human excerpts correctly classified as Human)
    Computes group means, standard deviations, mean difference, and Cohen's d effect size,
    ranked by |Cohen's d| descending so the researcher immediately sees which stylometric
    features most strongly drive false AI classifications.
    """
    fp_rows = [r for r in rows if r.get(group_key) is True]
    tn_rows = [r for r in rows if r.get(group_key) is False]
    if not fp_rows or not tn_rows:
        return []

    dim_lookup: Dict[str, Tuple[str, str]] = {}
    for dim in FEATURE_DIMENSIONS:
        for col in dim["columns"]:
            dim_lookup[col] = (dim["id"], dim["label"])

    results: List[Dict[str, Any]] = []
    for col in STYLOMETRIC_AI_CSV_COLUMNS:
        if col in NON_NUMERIC_FEATURE_COLUMNS:
            continue
        fp_vals: List[float] = []
        tn_vals: List[float] = []
        for r in fp_rows:
            v = r.get(col)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                fp_vals.append(float(v))
        for r in tn_rows:
            v = r.get(col)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                tn_vals.append(float(v))

        if len(fp_vals) < 2 or len(tn_vals) < 2:
            continue

        fp_mean = statistics.fmean(fp_vals)
        tn_mean = statistics.fmean(tn_vals)
        fp_sd = statistics.stdev(fp_vals)
        tn_sd = statistics.stdev(tn_vals)
        n1, n2 = len(fp_vals), len(tn_vals)
        pooled_var = (((n1 - 1) * (fp_sd ** 2)) + ((n2 - 1) * (tn_sd ** 2))) / max(n1 + n2 - 2, 1)
        pooled_sd = math.sqrt(max(pooled_var, 0.0))
        cohens_d = (fp_mean - tn_mean) / pooled_sd if pooled_sd > 1e-9 else 0.0
        abs_d = abs(cohens_d)
        magnitude = (
            "large" if abs_d >= 0.80
            else "medium" if abs_d >= 0.50
            else "small" if abs_d >= 0.20
            else "negligible"
        )
        dim_id, dim_label = dim_lookup.get(col, ("other", "Other"))
        results.append(
            {
                "feature": col,
                "dimension_id": dim_id,
                "dimension_label": dim_label,
                "fp_count": n1,
                "tn_count": n2,
                "fp_mean": round(fp_mean, 4),
                "fp_sd": round(fp_sd, 4),
                "tn_mean": round(tn_mean, 4),
                "tn_sd": round(tn_sd, 4),
                "mean_diff": round(fp_mean - tn_mean, 4),
                "cohens_d": round(cohens_d, 4),
                "abs_cohens_d": round(abs_d, 4),
                "effect_magnitude": magnitude,
                "direction": "higher_in_false_positives" if cohens_d > 0.01 else ("lower_in_false_positives" if cohens_d < -0.01 else "neutral"),
            }
        )

    results.sort(key=lambda x: x["abs_cohens_d"], reverse=True)
    return results
