"""Acoustic models for forced alignment, chosen by the lyrics' script.

Standalone (imported by path from the worker). Only checkpoints with a
licence that allows any use are listed; licences were read from each
model card. Deliberately absent: torchaudio's VoxPopuli FR/DE/ES/IT bundles
and Meta MMS (CC BY-NC), and community models without a stated licence
(he, hi, hr, gl) or non-commercial ones (vi, da).

Hugging Face checkpoints are loaded straight into torchaudio's wav2vec2
implementation, so the pack needs no ``transformers``.
"""
import json
import re
import unicodedata
from types import SimpleNamespace

# fairseq, MIT; fine-tuned on LibriSpeech 960 h. Replaced WAV2VEC2_ASR_BASE_960H
# (a third of the size): on the 20 English JamendoLyrics songs 90.5% of words
# within 0.2 s from untimed lyrics (was 86.8%) and 91.8% from line-timed ones
# (was 88.1%). The word step takes about twice as long; a 1.2 GB download.
ENGLISH = 'HUBERT_ASR_LARGE'
# The user's choice (settings 'english_model'): the old model stays for slow
# computers and small downloads.
ENGLISH_MODELS = {'accurate': ENGLISH, 'fast': 'WAV2VEC2_ASR_BASE_960H'}

# language -> (Hugging Face repo, licence)
HF_MODELS = {
    'ru': ('jonatasgrosman/wav2vec2-large-xlsr-53-russian', 'Apache-2.0'),
    'uk': ('Yehor/wav2vec2-xls-r-300m-uk-with-small-lm', 'Apache-2.0'),
    'el': ('jonatasgrosman/wav2vec2-large-xlsr-53-greek', 'Apache-2.0'),
    'ja': ('jonatasgrosman/wav2vec2-large-xlsr-53-japanese', 'Apache-2.0'),
    'zh': ('jonatasgrosman/wav2vec2-large-xlsr-53-chinese-zh-cn', 'Apache-2.0'),
    'ko': ('kresnik/wav2vec2-large-xlsr-korean', 'Apache-2.0'),
    'ar': ('jonatasgrosman/wav2vec2-large-xlsr-53-arabic', 'Apache-2.0'),
    'fa': ('jonatasgrosman/wav2vec2-large-xlsr-53-persian', 'Apache-2.0'),
    'ka': ('xsway/wav2vec2-large-xlsr-georgian', 'Apache-2.0'),
    'te': ('anuragshas/wav2vec2-large-xlsr-53-telugu', 'Apache-2.0'),
    'ml': ('gvs/wav2vec2-large-xlsr-malayalam', 'Apache-2.0'),
    'es': ('jonatasgrosman/wav2vec2-large-xlsr-53-spanish', 'Apache-2.0'),
    'fr': ('jonatasgrosman/wav2vec2-large-xlsr-53-french', 'Apache-2.0'),
    'de': ('jonatasgrosman/wav2vec2-large-xlsr-53-german', 'Apache-2.0'),
    'it': ('jonatasgrosman/wav2vec2-large-xlsr-53-italian', 'Apache-2.0'),
    # Latin-script languages: used when the language is known (transcription).
    'pt': ('jonatasgrosman/wav2vec2-large-xlsr-53-portuguese', 'Apache-2.0'),
    'nl': ('jonatasgrosman/wav2vec2-large-xlsr-53-dutch', 'Apache-2.0'),
    'pl': ('jonatasgrosman/wav2vec2-large-xlsr-53-polish', 'Apache-2.0'),
    'cs': ('comodoro/wav2vec2-xls-r-300m-cs-250', 'Apache-2.0'),
    'sk': ('comodoro/wav2vec2-xls-r-300m-sk-cv8', 'Apache-2.0'),
    'hu': ('jonatasgrosman/wav2vec2-large-xlsr-53-hungarian', 'Apache-2.0'),
    'fi': ('jonatasgrosman/wav2vec2-large-xlsr-53-finnish', 'Apache-2.0'),
    'tr': ('mpoyraz/wav2vec2-xls-r-300m-cv7-turkish', 'CC-BY-4.0'),
    'ro': ('gigant/romanian-wav2vec2', 'Apache-2.0'),
    'sv': ('KBLab/wav2vec2-large-voxrex-swedish', 'CC0-1.0'),
    'ca': ('softcatala/wav2vec2-large-xlsr-catala', 'Apache-2.0'),
    'id': ('cahya/wav2vec2-large-xlsr-indonesian', 'Apache-2.0'),
}

# Timed with the English model until their own is downloaded.
ENGLISH_READS = {'es', 'fr', 'de', 'it'}

NAMES = {'en': 'English', 'ru': 'Russian', 'uk': 'Ukrainian', 'el': 'Greek', 'ja': 'Japanese',
         'zh': 'Chinese', 'ko': 'Korean', 'ar': 'Arabic', 'fa': 'Persian', 'ka': 'Georgian',
         'te': 'Telugu', 'ml': 'Malayalam', 'pt': 'Portuguese', 'nl': 'Dutch', 'pl': 'Polish',
         'es': 'Spanish', 'fr': 'French', 'de': 'German', 'it': 'Italian', 'cs': 'Czech', 'sk': 'Slovak', 'hu': 'Hungarian', 'fi': 'Finnish', 'tr': 'Turkish',
         'ro': 'Romanian', 'sv': 'Swedish', 'ca': 'Catalan', 'id': 'Indonesian'}


def detect_language(text):
    """Best guess from the script; Latin text is aligned with the English model."""
    counts = {}
    for c in text:
        if not c.isalpha():
            continue
        name = unicodedata.name(c, '')
        script = name.split(' ')[0]
        if script in ('HIRAGANA', 'KATAKANA'):
            script = 'KANA'
        elif script == 'CJK':
            script = 'HAN'
        counts[script] = counts.get(script, 0) + 1
    if not counts:
        return None
    if counts.get('KANA'):
        return 'ja'  # Japanese mixes kana with kanji
    script = max(counts, key=counts.get)
    if script == 'CYRILLIC':
        return 'uk' if any(c in text.lower() for c in 'іїєґ') else 'ru'
    if script == 'ARABIC':
        return 'fa' if any(c in text for c in 'پچژگ') else 'ar'
    if script == 'LATIN':
        return latin_language(text)
    return {'LATIN': 'en', 'GREEK': 'el', 'HANGUL': 'ko', 'HAN': 'zh', 'GEORGIAN': 'ka',
            'TELUGU': 'te', 'MALAYALAM': 'ml'}.get(script)


# Very common words per Latin-script language with an aligner. Lyrics are
# short and repetitive, so a word list beats letter statistics here.
_STOPWORDS = {
    'en': 'the and you i to a it in my me of is that on your all be we for so no do this love dont im',
    'es': 'que no de la el y en un una los las me te mi tu es lo por con se para si como pero más yo ya muy cuando todo',
    'fr': 'je tu de la le les et un une des pas que qui dans pour ne est on nous vous mon ton mais sur avec plus moi toi ai',
    'de': 'ich du und die der das nicht ist ein eine mir mich dir dich es wir zu den auf mit für wie so wenn was noch nur bin',
    'it': 'che non di la il e un una mi ti è per con se ma come più sono io tu lo le gli del nel della anche perché quando',
    'pt': 'que não você eu de um uma o é se me com para mais meu minha te por ela ele isso tudo mas sem',
    'nl': 'de het een en ik je niet is dat van zijn op te mij me wat met maar voor ook nog als jij',
    'pl': 'nie się jak to że na co mnie ja jest ty mi już tak do ale czy jestem tylko bo by może',
    'cs': 'je to se že na jak já ty mi mě ale co tak jsem jsi už když jen bych by není',
    'sk': 'je to sa že na ako ja ty mi ma ale čo tak som si už keď len by nie aj',
    'hu': 'a az és nem hogy is de egy én te meg csak már mint ha ez mert van vagy volt',
    'fi': 'ja on en se ei minä sinä mä sä kun niin että mutta mun sun ole olen oot vaan',
    'tr': 've bir bu ben sen ne de da için gibi çok var yok mi ama beni seni artık her',
    'ro': 'și că nu de în la mă te eu tu e cu pe ce un o să am ești mai dar',
    'sv': 'och jag du det att är en som på i inte har med mig dig för men vi ett så',
    'ca': 'i que no la el de em et es amb per tu jo un una els les però tot quan',
    'id': 'aku kau yang dan di ini itu tak tidak ke dengan kita kamu ada akan untuk dari cinta',
}
_STOPWORDS = {lang: set(words.split()) for lang, words in _STOPWORDS.items()}


def latin_language(text):
    """'en' unless another language with an aligner clearly fits better."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    if len(words) < 8:
        return 'en'
    scores = {lang: sum(w in vocab for w in words) / len(words) for lang, vocab in _STOPWORDS.items()}
    best = max(scores, key=scores.get)
    if best != 'en' and scores[best] >= .12 and scores[best] > scores['en'] * 1.5:
        return best
    return 'en'


def tagged_language(text):
    """Language from an LRC ``[la:]`` / ``[lang:]`` / ``[language:]`` tag."""
    match = re.search(r'^\[(?:la|lang|language):\s*([A-Za-z]{2})', text or '', re.M | re.I)
    return match[1].lower() if match else None

# Wav2Vec2Config defaults, for config.json files that omit them.
_DEFAULTS = dict(feat_extract_norm='group', conv_dim=[512] * 7, conv_kernel=[10, 3, 3, 3, 3, 2, 2],
                 conv_stride=[5, 2, 2, 2, 2, 2, 2], conv_bias=False, hidden_size=768,
                 feat_proj_dropout=0.0, num_conv_pos_embeddings=128, num_conv_pos_embedding_groups=16,
                 num_hidden_layers=12, num_attention_heads=12, attention_dropout=0.1,
                 intermediate_size=3072, activation_dropout=0.1, hidden_dropout=0.1,
                 do_stable_layer_norm=False, layerdrop=0.1)

_PREFIXES = (('wav2vec2.feature_extractor.', 'feature_extractor.'),
             ('wav2vec2.feature_projection.', 'encoder.feature_projection.'),
             ('wav2vec2.encoder.', 'encoder.transformer.'),
             ('lm_head.', 'aux.'))


class ModelMissing(Exception):
    """The language model is not downloaded and downloading was not allowed."""


def _convert(state):
    out = {}
    for key, value in state.items():
        for old, new in _PREFIXES:
            if key.startswith(old):
                key = new + key[len(old):]
                break
        else:
            continue  # masked_spec_embed, adapters, ...
        key = key.replace('.parametrizations.weight.original0', '.weight_g')
        key = key.replace('.parametrizations.weight.original1', '.weight_v')
        out[key] = value
    return out


def load_hf(repo, allow_download):
    """Returns (model, labels, blank, normalize)."""
    import torch
    from torchaudio.models import wav2vec2_model
    from torchaudio.models.wav2vec2.utils.import_huggingface import _get_config
    try:
        from huggingface_hub import hf_hub_download
        from huggingface_hub.errors import EntryNotFoundError, LocalEntryNotFoundError
    except ImportError as exc:  # pragma: no cover - old pack
        raise ModelMissing('update the alignment pack') from exc

    def fetch(name):
        return hf_hub_download(repo, name, local_files_only=not allow_download)

    try:
        config = json.load(open(fetch('config.json'), encoding='utf-8'))
        vocab = json.load(open(fetch('vocab.json'), encoding='utf-8'))
    except LocalEntryNotFoundError as exc:
        raise ModelMissing(repo) from exc
    try:
        pre = json.load(open(fetch('preprocessor_config.json'), encoding='utf-8'))
    except (EntryNotFoundError, LocalEntryNotFoundError, OSError):
        pre = {}
    if vocab and isinstance(next(iter(vocab.values())), dict):
        vocab = next(iter(vocab.values()))  # multilingual tokenizer layout
    state = None
    for name in ('model.safetensors', 'pytorch_model.bin'):
        try:
            path = fetch(name)
        except (EntryNotFoundError, LocalEntryNotFoundError):
            continue
        if name.endswith('.safetensors'):
            from safetensors.torch import load_file
            state = load_file(path)
        else:
            state = torch.load(path, map_location='cpu', weights_only=True)
        break
    if state is None:
        raise ModelMissing(repo)
    cfg = SimpleNamespace(**{**_DEFAULTS, **config})
    size = config.get('vocab_size') or len(vocab)
    model = wav2vec2_model(**_get_config(cfg), aux_num_out=size)
    model.load_state_dict(_convert(state), strict=True)
    labels = [''] * size
    for token, index in vocab.items():
        if index < size:
            labels[index] = token
    pad = config.get('pad_token_id')
    blank = pad if isinstance(pad, int) and pad < size else next(
        (vocab[t] for t in ('<pad>', '[PAD]') if t in vocab), 0)
    return model.eval(), labels, blank, bool(pre.get('do_normalize', True))


def cached(language):
    """True if a language's model is already on disk (no network)."""
    if language in (None, 'en') or language not in HF_MODELS:
        return language == 'en'
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    repo = HF_MODELS[language][0]
    return isinstance(try_to_load_from_cache(repo, 'config.json'), str)
