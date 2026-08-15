# -*- coding: utf-8 -*-

import re

import config
from synthDriverHandler import getSynth
from speech.commands import LangChangeCommand

from .script_data import SCRIPT_RANGES
from .scripts import get_script
from .._speechcommand import WVLangChangeCommand

BASIC_LATIN = (
	"en", "ha", "so", "id", "la", "sw", "eu", "nr", "zu", "xh", "ss", "st", "tn", "ts",
)
EXTENDED_LATIN = (
	"cs", "af", "pl", "hr", "ro", "sk", "sl", "tr", "hu", "az", "et", "sq", "ca", "es",
	"gl", "fr", "de", "nl", "it", "da", "is", "nb", "sv", "fi", "lv", "pt", "ve", "lt",
	"tl", "cy", "vi", "no", "uz",
)
ALL_LATIN = BASIC_LATIN + EXTENDED_LATIN

CYRILLIC = ("ru", "uk", "be", "kk", "tt", "uz", "mn", "sr", "mk", "bg", "ky")
ARABIC = ("ar", "fa", "ps", "ur")
DEVANAGARI = ("hi", "sa", "mr", "ne")
CJK = ("zh", "ja", "ko")

SCRIPT_LANGUAGES = {
	"Latin": ALL_LATIN,
	"Cyrillic": CYRILLIC,
	"Arabic": ARABIC,
	"Devanagari": DEVANAGARI,
	"Han": CJK,
	"Hiragana": ("ja",),
	"Katakana": ("ja",),
	"Hangul": ("ko",),
	"Bopomofo": ("zh",),
	"Armenian": ("hy",),
	"Hebrew": ("he",),
	"Bengali": ("bn",),
	"Gurmukhi": ("pa",),
	"Greek": ("el",),
	"Gujarati": ("gu",),
	"Oriya": ("or",),
	"Tamil": ("ta",),
	"Telugu": ("te",),
	"Kannada": ("kn",),
	"Malayalam": ("ml",),
	"Sinhala": ("si",),
	"Thai": ("th",),
	"Lao": ("lo",),
	"Tibetan": ("bo",),
	"Myanmar": ("my",),
	"Georgian": ("ka",),
	"Mongolian": ("mn",),
	"Khmer": ("km",),
}
SCRIPT_CONFIG_KEYS = {
	"Latin": "latinCharactersLanguage",
	"Han": "CJKCharactersLanguage",
	"Arabic": "arabicCharactersLanguage",
}


def get_primary_language(locale: str) -> str:
	return locale.replace("-", "_").split("_", maxsplit=1)[0].lower()


# Scripts that always resolve to the current language without consulting the
# user configuration (see _language_for_character).
_COMMON_SCRIPTS = frozenset(("Common", "Inherited"))

# Compiled regex per primary language: matches every character that the
# detection algorithm resolves to that language (its own scripts plus
# Common/Inherited punctuation, digits and whitespace). Built once from the
# same SCRIPT_RANGES table used by get_script, so the character ranges are
# guaranteed to be identical. Used only as a fast-path precondition.
_FAST_PATH_RE_CACHE: dict[str, re.Pattern] = {}


def _fast_path_regex(primary_language: str) -> re.Pattern | None:
	regex = _FAST_PATH_RE_CACHE.get(primary_language)
	if regex is not None:
		return regex
	scripts = {
		script
		for script, languages in SCRIPT_LANGUAGES.items()
		if primary_language in languages
	}
	scripts |= _COMMON_SCRIPTS
	# Each range is written as an explicit \uXXXX / \UXXXXXXXX escape so
	# characters such as backslash, ']', '^' and '-' inside the ranges can
	# never break the character class. The '+' makes the class match a whole
	# run, which is what fullmatch() needs.
	def _hex_escape(cp):
		if cp <= 0xFFFF:
			return "\\u{:04x}".format(cp)
		return "\\U{:08x}".format(cp)

	chunks = []
	for start, end, script in SCRIPT_RANGES:
		if script not in scripts:
			continue
		if start == end:
			chunks.append(_hex_escape(start))
		else:
			chunks.append("{}-{}".format(_hex_escape(start), _hex_escape(end)))
	regex = re.compile("[" + "".join(chunks) + "]+") if chunks else None
	_FAST_PATH_RE_CACHE[primary_language] = regex
	return regex


class LanguageDetector(object):
	""" Provides functionality to add guessed language commands to NVDA speech sequences.
	Unicode ranges and user configuration are used to guess the language."""
	def __init__(self, availableLanguages, speechSymbols=None):
		self.speechSymbols = speechSymbols
		self.availableLanguages = frozenset(get_primary_language(lang) for lang in availableLanguages)
		# Caches the resolved language for a (script, current_language[, configured])
		# input tuple. availableLanguages is immutable after __init__, and the
		# configured value is part of the key, so the cached results can never
		# go stale.
		self._find_cache = {}

	def find_language_for_script(self, script, current_language, auto_language_switching=None):
		candidates = SCRIPT_LANGUAGES.get(script, ())
		current_primary = get_primary_language(current_language)
		if not candidates or current_primary in candidates:
			return current_language
		config_key = SCRIPT_CONFIG_KEYS.get(script)
		if config_key is None:
			cache_key = (script, current_language)
		else:
			if auto_language_switching is None:
				auto_language_switching = config.conf["WorldVoice"]["autoLanguageSwitching"]
			configured = auto_language_switching[config_key]
			cache_key = (script, current_language, configured)
		try:
			return self._find_cache[cache_key]
		except KeyError:
			pass
		if config_key is not None:
			configured_primary = get_primary_language(configured)
			if configured_primary in candidates and configured_primary in self.availableLanguages:
				result = configured
			else:
				result = self._first_available_candidate(candidates, current_language)
		else:
			result = self._first_available_candidate(candidates, current_language)
		self._find_cache[cache_key] = result
		return result

	def _first_available_candidate(self, candidates, current_language):
		for candidate in candidates:
			if candidate in self.availableLanguages:
				return candidate
		return current_language

	def _language_for_character(self, character, current_language, base_language, auto_language_switching=None):
		if character.isdigit():
			if auto_language_switching is None:
				auto_language_switching = config.conf["WorldVoice"]["autoLanguageSwitching"]
			if auto_language_switching["ignoreNumbersInLanguageDetection"]:
				return current_language
			return base_language
		script = get_script(ord(character))
		if script in (None, "Common", "Inherited"):
			return current_language
		return self.find_language_for_script(script, current_language, auto_language_switching)

	def add_detected_language_commands(self, speechSequence):
		defaultLang = getSynth().language
		curLang = defaultLang
		tmpLang = curLang
		auto_language_switching = config.conf["WorldVoice"]["autoLanguageSwitching"]
		for command in speechSequence:
			if isinstance(command, (LangChangeCommand, WVLangChangeCommand)):
				curLang = command.lang or defaultLang
				tmpLang = curLang
				yield command
			elif isinstance(command, str):
				# Fast path: if no language change has happened yet in this
				# sequence and every character of the item resolves to the
				# current language (chars of the current language's scripts,
				# Common/Inherited punctuation, digits and whitespace) and no
				# speech-symbol override applies, the item passes through
				# unchanged. The character set is computed from the very same
				# SCRIPT_RANGES table used by get_script, so any character the
				# algorithm would reassign to another language fails the match
				# and is handled by the slow path below, byte-for-byte as before.
				if command and curLang and tmpLang and get_primary_language(curLang) == get_primary_language(tmpLang):
					if self.speechSymbols is None or not any(c in self.speechSymbols.symbols for c in command):
						fast_regex = _fast_path_regex(get_primary_language(tmpLang))
						if fast_regex is not None and fast_regex.fullmatch(command):
							yield command
							continue
				buffer = []
				for c in command:
					if self.speechSymbols and c in self.speechSymbols.symbols:
						symbol = self.speechSymbols.symbols[c]
						text = symbol.replacement if symbol.replacement and c not in "0123456789" else c
						targetLang = symbol.language if symbol.mode == 1 else tmpLang
					else:
						text = c
						targetLang = self._language_for_character(c, tmpLang, curLang, auto_language_switching)

					if get_primary_language(targetLang) != get_primary_language(tmpLang):
						if buffer:
							yield "".join(buffer)
							buffer = []
						yield WVLangChangeCommand(targetLang)
						tmpLang = targetLang
					buffer.append(text)
				if buffer:
					yield "".join(buffer)
			else:
				yield command

	def process_for_spelling(self, text, locale=None):
		default_language = locale if locale is not None else getSynth().language
		current_language = default_language
		auto_language_switching = config.conf["WorldVoice"]["autoLanguageSwitching"]
		buffer = []
		for character in text:
			if character.isspace() or character.isdigit():
				target_language = default_language
			else:
				script = get_script(ord(character))
				if script in (None, "Common", "Inherited"):
					target_language = current_language
				else:
					target_language = self.find_language_for_script(script, current_language, auto_language_switching)

			if get_primary_language(target_language) == get_primary_language(default_language):
				target_language = default_language
			if get_primary_language(target_language) != get_primary_language(current_language):
				if buffer:
					yield "".join(buffer), current_language
					buffer = []
				current_language = target_language
			buffer.append(character)
		if buffer:
			yield "".join(buffer), current_language
