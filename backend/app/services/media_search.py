from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import String, and_, bindparam, case, cast, func, literal, or_, select, text

from backend.app.models.entities import (
    JellyfinItem,
    JellyfinMediaMatch,
    LibraryRoot,
    MediaFile,
    MediaFormat,
)
from backend.app.services.languages import expand_language_search_terms
from backend.app.services.resolution_categories import (
    ResolutionCategory,
    default_resolution_categories,
    resolution_category_search_terms,
)


class SearchValidationError(ValueError):
    pass


@dataclass(frozen=True)
class LibraryFileSearchFilters:
    file_search: str = ""
    search_container: str = ""
    search_size: str = ""
    search_quality_score: str = ""
    search_bitrate: str = ""
    search_audio_bitrate: str = ""
    search_bit_depth: str = ""
    search_video_codec: str = ""
    search_resolution: str = ""
    search_hdr_type: str = ""
    search_duration: str = ""
    search_audio_codecs: str = ""
    search_audio_spatial_profiles: str = ""
    search_audio_languages: str = ""
    search_jellyfin_name: str = ""
    search_audio_title: str = ""
    search_audio_artist: str = ""
    search_audio_album: str = ""
    search_audio_album_artist: str = ""
    search_audio_genre: str = ""
    search_audio_date: str = ""
    search_audio_disc: str = ""
    search_audio_composer: str = ""
    search_audio_channels: str = ""
    search_sample_rate: str = ""
    search_track_number: str = ""
    search_bit_rate_mode: str = ""
    search_has_embedded_cover: str = ""
    search_chapter_count: str = ""
    search_chapter_titles: str = ""
    search_audiobook_narrator: str = ""
    search_audiobook_author: str = ""
    search_audiobook_publisher: str = ""
    search_audiobook_series: str = ""
    search_audiobook_series_part: str = ""
    search_audiobook_description: str = ""
    search_audiobook_copyright: str = ""
    search_audiobook_asin: str = ""
    search_audiobook_isbn: str = ""
    search_audiobook_language: str = ""
    search_audiobook_abridged: str = ""
    search_subtitle_languages: str = ""
    search_subtitle_codecs: str = ""
    search_subtitle_sources: str = ""

    def normalized(self) -> LibraryFileSearchFilters:
        return LibraryFileSearchFilters(
            file_search=self.file_search.strip(),
            search_container=self.search_container.strip(),
            search_size=self.search_size.strip(),
            search_quality_score=self.search_quality_score.strip(),
            search_bitrate=self.search_bitrate.strip(),
            search_audio_bitrate=self.search_audio_bitrate.strip(),
            search_bit_depth=self.search_bit_depth.strip(),
            search_video_codec=self.search_video_codec.strip(),
            search_resolution=self.search_resolution.strip(),
            search_hdr_type=self.search_hdr_type.strip(),
            search_duration=self.search_duration.strip(),
            search_audio_codecs=self.search_audio_codecs.strip(),
            search_audio_spatial_profiles=self.search_audio_spatial_profiles.strip(),
            search_audio_languages=self.search_audio_languages.strip(),
            search_jellyfin_name=self.search_jellyfin_name.strip(),
            search_audio_title=self.search_audio_title.strip(),
            search_audio_artist=self.search_audio_artist.strip(),
            search_audio_album=self.search_audio_album.strip(),
            search_audio_album_artist=self.search_audio_album_artist.strip(),
            search_audio_genre=self.search_audio_genre.strip(),
            search_audio_date=self.search_audio_date.strip(),
            search_audio_disc=self.search_audio_disc.strip(),
            search_audio_composer=self.search_audio_composer.strip(),
            search_audio_channels=self.search_audio_channels.strip(),
            search_sample_rate=self.search_sample_rate.strip(),
            search_track_number=self.search_track_number.strip(),
            search_bit_rate_mode=self.search_bit_rate_mode.strip(),
            search_has_embedded_cover=self.search_has_embedded_cover.strip(),
            search_chapter_count=self.search_chapter_count.strip(),
            search_chapter_titles=self.search_chapter_titles.strip(),
            search_audiobook_narrator=self.search_audiobook_narrator.strip(),
            search_audiobook_author=self.search_audiobook_author.strip(),
            search_audiobook_publisher=self.search_audiobook_publisher.strip(),
            search_audiobook_series=self.search_audiobook_series.strip(),
            search_audiobook_series_part=self.search_audiobook_series_part.strip(),
            search_audiobook_description=self.search_audiobook_description.strip(),
            search_audiobook_copyright=self.search_audiobook_copyright.strip(),
            search_audiobook_asin=self.search_audiobook_asin.strip(),
            search_audiobook_isbn=self.search_audiobook_isbn.strip(),
            search_audiobook_language=self.search_audiobook_language.strip(),
            search_audiobook_abridged=self.search_audiobook_abridged.strip(),
            search_subtitle_languages=self.search_subtitle_languages.strip(),
            search_subtitle_codecs=self.search_subtitle_codecs.strip(),
            search_subtitle_sources=self.search_subtitle_sources.strip(),
        )

    def active(self) -> dict[str, str]:
        normalized = self.normalized()
        return {
            key: value
            for key, value in normalized.__dict__.items()
            if value
        }


@dataclass(frozen=True)
class SearchTerm:
    value: str
    negated: bool = False


_COMPARATOR_RE = re.compile(r"^\s*(>=|<=|>|<|=)?\s*(.*?)\s*$")
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?i?b|b)?\s*$", re.IGNORECASE)
_BITRATE_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(bps|bit/s|[kmgt]?bps|[kmgt]?b/s|[kmgt]?bit/s)?\s*$",
    re.IGNORECASE,
)
_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([smhd])", re.IGNORECASE)
_RESOLUTION_RE = re.compile(r"^\s*(\d{2,5})\s*x\s*(\d{2,5})\s*$", re.IGNORECASE)

_SIZE_UNITS = {
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}
_BITRATE_UNITS = {
    "bps": 1,
    "bit/s": 1,
    "b/s": 1,
    "kbps": 1000,
    "kbit/s": 1000,
    "kb/s": 1000,
    "mbps": 1000**2,
    "mbit/s": 1000**2,
    "mb/s": 1000**2,
    "gbps": 1000**3,
    "gbit/s": 1000**3,
    "gb/s": 1000**3,
    "tbps": 1000**4,
    "tbit/s": 1000**4,
    "tb/s": 1000**4,
}
_HDR_TOKEN_ALIASES = {
    "dv": {"dv", "dolby vision"},
    "dovi": {"dovi", "dolby vision"},
}
_NUMERIC_FIELD_LABELS = {
    "size": "size",
    "quality_score": "quality score",
    "bitrate": "bitrate",
    "audio_bitrate": "audio bitrate",
    "bit_depth": "bit depth",
    "duration": "duration",
    "audio_channels": "audio channels",
    "sample_rate": "sample rate",
    "chapter_count": "chapter count",
}


def search_tokens(search: str) -> list[str]:
    return [token.strip().lower() for token in re.split(r"[\s,]+", search) if token.strip()]


def search_terms(search: str) -> list[SearchTerm]:
    terms: list[SearchTerm] = []

    for segment in search.split(","):
        candidate = segment.strip()
        if not candidate:
            continue

        segment_negated = candidate.startswith("!")
        if segment_negated:
            candidate = candidate[1:].strip()
        if not candidate:
            continue

        for raw_token in candidate.split():
            token = raw_token.strip().lower()
            if not token:
                continue

            negated = segment_negated
            if token.startswith("!"):
                negated = True
                token = token[1:].strip()
            if not token:
                continue

            terms.append(SearchTerm(value=token, negated=negated))

    return terms


def resolution_label_expr(primary_video_streams):
    return case(
        (
            and_(primary_video_streams.c.width.is_not(None), primary_video_streams.c.height.is_not(None)),
            cast(primary_video_streams.c.width, String) + literal("x") + cast(primary_video_streams.c.height, String),
        ),
        else_="",
    )


def resolution_max_edge_expr(primary_video_streams):
    return func.max(primary_video_streams.c.width, primary_video_streams.c.height)


def resolution_min_edge_expr(primary_video_streams):
    return func.min(primary_video_streams.c.width, primary_video_streams.c.height)


def match_patterns(expression, patterns: list[str]):
    return or_(*(func.lower(func.coalesce(expression, "")).like(pattern) for pattern in patterns))


def _fts_quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _fts_match_clause(query_text: str, parameter_name: str):
    return text(
        "media_files.id IN ("
        "SELECT rowid FROM media_file_search_fts "
        f"WHERE media_file_search_fts MATCH :{parameter_name}"
        ")"
    ).bindparams(bindparam(parameter_name, query_text))


def _fts_terms_query(values: set[str] | list[str]) -> str:
    return " OR ".join(_fts_quote(value) for value in sorted(set(values)) if value)


def _apply_clause(query, clause, *, negated: bool = False):
    return query.where(~clause if negated else clause)


def token_matches_source(token: str, source_label: str) -> bool:
    return bool(token) and source_label.startswith(token)


def apply_legacy_search(
    query,
    primary_video_streams,
    audio_aggregates,
    subtitle_aggregates,
    search: str,
    *,
    use_fts: bool = False,
):
    resolution_label = resolution_label_expr(primary_video_streams)

    for token_index, token in enumerate(search_tokens(search)):
        patterns = {f"%{token}%"}
        for language_term in expand_language_search_terms(token):
            patterns.add(f"%{language_term}%")
        pattern_list = sorted(patterns)

        source_matches = []
        if any(token_matches_source(pattern.strip("%"), "internal") for pattern in pattern_list):
            source_matches.append(func.coalesce(subtitle_aggregates.c.has_internal_subtitles, 0) == 1)
        if any(token_matches_source(pattern.strip("%"), "external") for pattern in pattern_list):
            source_matches.append(func.coalesce(subtitle_aggregates.c.has_external_subtitles, 0) == 1)

        if use_fts and len(token) >= 3:
            fts_values = {pattern.strip("%") for pattern in pattern_list}
            query = query.where(
                or_(
                    _fts_match_clause(
                        _fts_terms_query(fts_values),
                        f"legacy_fts_{token_index}",
                    ),
                    MediaFile.library_root.has(
                        match_patterns(LibraryRoot.display_name, pattern_list)
                    ),
                    match_patterns(resolution_label, pattern_list),
                )
            )
            continue

        query = query.where(
            or_(
                match_patterns(MediaFile.filename, pattern_list),
                match_patterns(MediaFile.relative_path, pattern_list),
                MediaFile.library_root.has(match_patterns(LibraryRoot.display_name, pattern_list)),
                match_patterns(MediaFile.extension, pattern_list),
                match_patterns(primary_video_streams.c.codec, pattern_list),
                match_patterns(primary_video_streams.c.hdr_type, pattern_list),
                match_patterns(resolution_label, pattern_list),
                match_patterns(audio_aggregates.c.audio_codecs_search, pattern_list),
                match_patterns(audio_aggregates.c.audio_spatial_profiles_search, pattern_list),
                match_patterns(audio_aggregates.c.audio_languages_search, pattern_list),
                match_patterns(MediaFile.audio_metadata_search, pattern_list),
                match_patterns(subtitle_aggregates.c.subtitle_languages_search, pattern_list),
                match_patterns(subtitle_aggregates.c.subtitle_codecs_search, pattern_list),
                or_(*source_matches) if source_matches else literal(False),
            )
        )
    return query


def _comparison_clause(expression, operator: str, value: float | int):
    if operator == ">":
        return expression > value
    if operator == ">=":
        return expression >= value
    if operator == "<":
        return expression < value
    if operator == "<=":
        return expression <= value
    return expression == value


def _parse_comparison(raw_value: str, field_key: str) -> tuple[str, str]:
    match = _COMPARATOR_RE.match(raw_value)
    if not match:
        raise SearchValidationError(f"Invalid search expression for {_NUMERIC_FIELD_LABELS[field_key]}")

    operator = match.group(1) or "="
    value = match.group(2).strip()
    if not value:
        raise SearchValidationError(f"Invalid search expression for {_NUMERIC_FIELD_LABELS[field_key]}")
    return operator, value


def _parse_numeric_comparisons(raw_value: str, field_key: str) -> list[tuple[str, str]]:
    comparisons: list[tuple[str, str]] = []
    for segment in raw_value.split(","):
        candidate = segment.strip()
        if not candidate:
            raise SearchValidationError(f"Invalid search expression for {_NUMERIC_FIELD_LABELS[field_key]}")
        comparisons.append(_parse_comparison(candidate, field_key))
    return comparisons


def _parse_size_value(raw_value: str) -> int:
    match = _SIZE_RE.match(raw_value)
    if not match:
        raise SearchValidationError("Invalid search expression for size")

    amount = float(match.group(1))
    unit = (match.group(2) or "b").lower()
    multiplier = _SIZE_UNITS.get(unit)
    if multiplier is None:
        raise SearchValidationError("Invalid search expression for size")
    return int(amount * multiplier)


def _parse_duration_value(raw_value: str) -> float:
    consumed = []
    total_seconds = 0.0

    for match in _DURATION_PART_RE.finditer(raw_value):
        consumed.append(match.group(0))
        amount = float(match.group(1))
        unit = match.group(2).lower()
        if unit == "s":
            total_seconds += amount
        elif unit == "m":
            total_seconds += amount * 60
        elif unit == "h":
            total_seconds += amount * 3600
        else:
            total_seconds += amount * 86400

    normalized_source = re.sub(r"\s+", "", raw_value).lower()
    normalized_consumed = "".join(part.replace(" ", "").lower() for part in consumed)
    if not consumed or normalized_source != normalized_consumed:
        raise SearchValidationError("Invalid search expression for duration")
    return total_seconds


def _parse_bitrate_value(raw_value: str) -> int:
    match = _BITRATE_RE.match(raw_value)
    if not match:
        raise SearchValidationError("Invalid search expression for bitrate")

    amount = float(match.group(1))
    unit = (match.group(2) or "bps").lower()
    multiplier = _BITRATE_UNITS.get(unit)
    if multiplier is None:
        raise SearchValidationError("Invalid search expression for bitrate")
    return int(amount * multiplier)


def _parse_quality_score_value(raw_value: str) -> int:
    candidate = raw_value.strip()
    if not re.fullmatch(r"\d+", candidate):
        raise SearchValidationError("Invalid search expression for quality score")

    score = int(candidate)
    if score < 1 or score > 10:
        raise SearchValidationError("Invalid search expression for quality score")
    return score


def _parse_bit_depth_value(raw_value: str) -> int:
    candidate = raw_value.strip()
    if not re.fullmatch(r"\d+", candidate):
        raise SearchValidationError("Invalid search expression for bit depth")
    bit_depth = int(candidate)
    if bit_depth <= 0:
        raise SearchValidationError("Invalid search expression for bit depth")
    return bit_depth


def _text_token_patterns(token: str) -> list[str]:
    return [f"%{token}%"]


def _video_codec_token_patterns(token: str) -> list[str]:
    aliases = {
        "h.264": ("h264",),
        "h264": ("h.264",),
        "h.265": ("h265", "hevc"),
        "h265": ("h.265", "hevc"),
        "hevc": ("h265", "h.265"),
    }
    return [f"%{value}%" for value in (token, *aliases.get(token, ()))]


def _language_token_patterns(token: str) -> list[str]:
    return sorted({f"%{term}%" for term in expand_language_search_terms(token)})


def _hdr_token_patterns(token: str) -> list[str]:
    patterns = {f"%{token}%"}
    for alias in _HDR_TOKEN_ALIASES.get(token, {token}):
        patterns.add(f"%{alias}%")
    return sorted(patterns)


def _apply_text_filter(
    query,
    expression,
    raw_value: str,
    token_builder=_text_token_patterns,
    *,
    use_fts: bool = False,
    fts_columns: tuple[str, ...] = (),
    fts_parameter_prefix: str = "text",
):
    for term_index, term in enumerate(search_terms(raw_value)):
        patterns = token_builder(term.value)
        if use_fts and fts_columns and len(term.value) >= 3:
            values = sorted({pattern.strip("%") for pattern in patterns})
            fts_query = " OR ".join(
                f"{column} : {_fts_quote(value)}"
                for column in fts_columns
                for value in values
            )
            query = _apply_clause(
                query,
                _fts_match_clause(
                    fts_query,
                    f"{fts_parameter_prefix}_{term_index}",
                ),
                negated=term.negated,
            )
            continue
        query = _apply_clause(
            query,
            match_patterns(expression, patterns),
            negated=term.negated,
        )
    return query


def _apply_file_search_filter(query, raw_value: str, *, use_fts: bool = False):
    for term_index, term in enumerate(search_terms(raw_value)):
        patterns = _text_token_patterns(term.value)
        if use_fts and len(term.value) >= 3:
            query = _apply_clause(
                query,
                or_(
                    _fts_match_clause(
                        " OR ".join(
                            f"{column} : {_fts_quote(term.value)}"
                            for column in ("filename", "relative_path", "extension")
                        ),
                        f"file_fts_{term_index}",
                    ),
                    MediaFile.library_root.has(
                        match_patterns(LibraryRoot.display_name, patterns)
                    ),
                ),
                negated=term.negated,
            )
            continue
        query = _apply_clause(
            query,
            or_(
                match_patterns(MediaFile.filename, patterns),
                match_patterns(MediaFile.relative_path, patterns),
                MediaFile.library_root.has(match_patterns(LibraryRoot.display_name, patterns)),
                match_patterns(MediaFile.extension, patterns),
            ),
            negated=term.negated,
        )
    return query


def _resolution_category_clause(primary_video_streams, category_id: str, resolution_categories: list[ResolutionCategory]):
    categories = list(resolution_categories or default_resolution_categories())
    target_index = next((index for index, category in enumerate(categories) if category.id == category_id), None)
    if target_index is None:
        return literal(False)

    max_edge = func.coalesce(resolution_max_edge_expr(primary_video_streams), -1)
    min_edge = func.coalesce(resolution_min_edge_expr(primary_video_streams), -1)
    target = categories[target_index]
    clause = and_(max_edge >= target.min_width, min_edge >= target.min_height)
    higher_categories = categories[:target_index]
    if not higher_categories:
        return clause
    return and_(
        clause,
        ~or_(
            *[
                and_(max_edge >= category.min_width, min_edge >= category.min_height)
                for category in higher_categories
            ]
        ),
    )


def _apply_resolution_filter(query, primary_video_streams, raw_value: str, resolution_categories: list[ResolutionCategory]):
    resolution_label = resolution_label_expr(primary_video_streams)
    category_terms = resolution_category_search_terms(resolution_categories)

    for term in search_terms(re.sub(r"([<>]=?)\s+", r"\1", raw_value)):
        comparison = re.fullmatch(r"(<=|>=|<|>)(.+)", term.value)
        if comparison and (category_id := category_terms.get(comparison[2])) is not None:
            operator = comparison[1]
            target_index = next(index for index, category in enumerate(resolution_categories) if category.id == category_id)
            boundary = target_index + (operator in {"<", ">="})
            max_edge = func.coalesce(resolution_max_edge_expr(primary_video_streams), 0)
            min_edge = func.coalesce(resolution_min_edge_expr(primary_video_streams), 0)
            upper_categories = [
                and_(max_edge >= category.min_width, min_edge >= category.min_height)
                for category in resolution_categories[:boundary]
            ]
            upper = or_(*upper_categories) if upper_categories else literal(False)
            clause = and_(min_edge > 0, ~upper if operator.startswith("<") else upper)
            query = _apply_clause(query, clause, negated=term.negated)
            continue

        resolution_match = _RESOLUTION_RE.match(term.value)
        if resolution_match:
            width = int(resolution_match.group(1))
            height = int(resolution_match.group(2))
            query = _apply_clause(
                query,
                and_(
                    func.coalesce(primary_video_streams.c.width, -1) == width,
                    func.coalesce(primary_video_streams.c.height, -1) == height,
                ),
                negated=term.negated,
            )
            continue

        category_id = category_terms.get(term.value)
        if category_id is not None:
            query = _apply_clause(
                query,
                _resolution_category_clause(primary_video_streams, category_id, resolution_categories),
                negated=term.negated,
            )
            continue

        query = _apply_clause(
            query,
            match_patterns(resolution_label, _text_token_patterns(term.value)),
            negated=term.negated,
        )

    return query


def _apply_hdr_filter(query, primary_video_streams, raw_value: str):
    for term in search_terms(raw_value):
        if term.value == "sdr":
            query = _apply_clause(
                query,
                func.length(func.trim(func.coalesce(primary_video_streams.c.hdr_type, ""))) == 0,
                negated=term.negated,
            )
            continue
        query = _apply_clause(
            query,
            match_patterns(primary_video_streams.c.hdr_type, _hdr_token_patterns(term.value)),
            negated=term.negated,
        )
    return query


def _apply_subtitle_source_filter(query, subtitle_aggregates, raw_value: str):
    for term in search_terms(raw_value):
        source_matches = []
        if token_matches_source(term.value, "internal"):
            source_matches.append(func.coalesce(subtitle_aggregates.c.has_internal_subtitles, 0) == 1)
        if token_matches_source(term.value, "external"):
            source_matches.append(func.coalesce(subtitle_aggregates.c.has_external_subtitles, 0) == 1)

        query = _apply_clause(query, or_(*source_matches) if source_matches else literal(False), negated=term.negated)

    return query


def _apply_numeric_filter(query, expression, raw_value: str, parser, field_key: str):
    query = query.where(expression.is_not(None))
    for operator, value in _parse_numeric_comparisons(raw_value, field_key):
        parsed_value = parser(value)
        query = query.where(_comparison_clause(expression, operator, parsed_value))
    return query


def apply_field_search_filters(
    query,
    primary_video_streams,
    audio_aggregates,
    subtitle_aggregates,
    filters: LibraryFileSearchFilters | None,
    bitrate_expression=None,
    audio_bitrate_expression=None,
    bit_depth_expression=None,
    duration_expression=None,
    resolution_categories: list[ResolutionCategory] | None = None,
    use_fts: bool = False,
):
    if filters is None:
        return query

    normalized = filters.normalized()
    if normalized.file_search:
        query = _apply_file_search_filter(
            query,
            normalized.file_search,
            use_fts=use_fts,
        )
    if normalized.search_container:
        query = _apply_text_filter(
            query,
            MediaFile.extension,
            normalized.search_container,
            use_fts=use_fts,
            fts_columns=("extension",),
            fts_parameter_prefix="container_fts",
        )
    if normalized.search_size:
        query = _apply_numeric_filter(query, MediaFile.size_bytes, normalized.search_size, _parse_size_value, "size")
    if normalized.search_quality_score:
        query = _apply_numeric_filter(
            query,
            MediaFile.quality_score,
            normalized.search_quality_score,
            _parse_quality_score_value,
            "quality_score",
        )
    if normalized.search_bitrate:
        query = _apply_numeric_filter(
            query,
            bitrate_expression,
            normalized.search_bitrate,
            _parse_bitrate_value,
            "bitrate",
        )
    if normalized.search_audio_bitrate:
        query = _apply_numeric_filter(
            query,
            audio_bitrate_expression,
            normalized.search_audio_bitrate,
            _parse_bitrate_value,
            "audio_bitrate",
        )
    if normalized.search_bit_depth:
        query = _apply_numeric_filter(
            query,
            bit_depth_expression,
            normalized.search_bit_depth,
            _parse_bit_depth_value,
            "bit_depth",
        )
    if normalized.search_video_codec:
        query = _apply_text_filter(
            query,
            primary_video_streams.c.codec,
            normalized.search_video_codec,
            token_builder=_video_codec_token_patterns,
            use_fts=use_fts,
            fts_columns=("primary_video_codec",),
            fts_parameter_prefix="video_codec_fts",
        )
    if normalized.search_resolution:
        query = _apply_resolution_filter(
            query,
            primary_video_streams,
            normalized.search_resolution,
            list(resolution_categories or default_resolution_categories()),
        )
    if normalized.search_hdr_type:
        query = _apply_hdr_filter(query, primary_video_streams, normalized.search_hdr_type)
    if normalized.search_duration:
        query = _apply_numeric_filter(
            query,
            duration_expression if duration_expression is not None else MediaFormat.duration,
            normalized.search_duration,
            _parse_duration_value,
            "duration",
        )
    if normalized.search_audio_codecs:
        query = _apply_text_filter(
            query,
            audio_aggregates.c.audio_codecs_search,
            normalized.search_audio_codecs,
            use_fts=use_fts,
            fts_columns=("audio_codecs_search",),
            fts_parameter_prefix="audio_codecs_fts",
        )
    if normalized.search_audio_spatial_profiles:
        query = _apply_text_filter(
            query,
            audio_aggregates.c.audio_spatial_profiles_search,
            normalized.search_audio_spatial_profiles,
            use_fts=use_fts,
            fts_columns=("audio_spatial_profiles_search",),
            fts_parameter_prefix="audio_spatial_fts",
        )
    if normalized.search_audio_languages:
        query = _apply_text_filter(
            query,
            audio_aggregates.c.audio_languages_search,
            normalized.search_audio_languages,
            _language_token_patterns,
            use_fts=use_fts,
            fts_columns=("audio_languages_search",),
            fts_parameter_prefix="audio_languages_fts",
        )
    if normalized.search_jellyfin_name:
        jellyfin_title = (
            select(JellyfinItem.title)
            .join(
                JellyfinMediaMatch,
                JellyfinMediaMatch.jellyfin_item_id == JellyfinItem.id,
            )
            .where(
                JellyfinMediaMatch.media_file_id == MediaFile.id,
                JellyfinMediaMatch.status == "matched",
            )
            .limit(1)
            .scalar_subquery()
        )
        query = _apply_text_filter(query, jellyfin_title, normalized.search_jellyfin_name)
    text_filters = (
        ("search_audio_title", MediaFile.audio_title, "audio_title"),
        ("search_audio_artist", MediaFile.audio_artist, "audio_artist"),
        ("search_audio_album", MediaFile.audio_album, "audio_album"),
        ("search_audio_album_artist", MediaFile.audio_album_artist, "audio_album_artist"),
        ("search_audio_genre", MediaFile.audio_genre, "audio_genre"),
        ("search_audio_date", MediaFile.audio_date, "audio_date"),
        ("search_audio_disc", MediaFile.audio_disc, "audio_disc"),
        ("search_audio_composer", MediaFile.audio_composer, "audio_composer"),
        ("search_track_number", MediaFile.track_number, "track_number"),
        ("search_bit_rate_mode", MediaFile.bit_rate_mode, "bit_rate_mode"),
        ("search_chapter_titles", MediaFile.chapter_titles_search, "chapter_titles_search"),
        ("search_audiobook_narrator", MediaFile.audiobook_narrator, "audiobook_narrator"),
        ("search_audiobook_author", MediaFile.audiobook_author, "audiobook_author"),
        ("search_audiobook_publisher", MediaFile.audiobook_publisher, "audiobook_publisher"),
        ("search_audiobook_series", MediaFile.audiobook_series, "audiobook_series"),
        ("search_audiobook_series_part", MediaFile.audiobook_series_part, "audiobook_series_part"),
        ("search_audiobook_description", MediaFile.audiobook_description, "audiobook_description"),
        ("search_audiobook_copyright", MediaFile.audiobook_copyright, "audiobook_copyright"),
        ("search_audiobook_asin", MediaFile.audiobook_asin, "audiobook_asin"),
        ("search_audiobook_isbn", MediaFile.audiobook_isbn, "audiobook_isbn"),
        ("search_audiobook_language", MediaFile.audiobook_language, "audiobook_language"),
        ("search_audiobook_abridged", MediaFile.audiobook_abridged, "audiobook_abridged"),
    )
    for field_name, expression, fts_column in text_filters:
        value = getattr(normalized, field_name)
        if value:
            query = _apply_text_filter(
                query,
                expression,
                value,
                use_fts=use_fts,
                fts_columns=(fts_column,),
                fts_parameter_prefix=f"{fts_column}_fts",
            )
    if normalized.search_audio_channels:
        query = _apply_numeric_filter(query, MediaFile.audio_channels, normalized.search_audio_channels, int, "audio_channels")
    if normalized.search_sample_rate:
        query = _apply_numeric_filter(query, MediaFile.sample_rate, normalized.search_sample_rate, int, "sample_rate")
    if normalized.search_chapter_count:
        query = _apply_numeric_filter(query, MediaFile.chapter_count, normalized.search_chapter_count, int, "chapter_count")
    if normalized.search_has_embedded_cover:
        query = _apply_text_filter(
            query,
            case((MediaFile.has_embedded_cover.is_(True), literal("yes")), else_=literal("no")),
            normalized.search_has_embedded_cover,
        )
    if normalized.search_subtitle_languages:
        query = _apply_text_filter(
            query,
            subtitle_aggregates.c.subtitle_languages_search,
            normalized.search_subtitle_languages,
            _language_token_patterns,
            use_fts=use_fts,
            fts_columns=("subtitle_languages_search",),
            fts_parameter_prefix="subtitle_languages_fts",
        )
    if normalized.search_subtitle_codecs:
        query = _apply_text_filter(
            query,
            subtitle_aggregates.c.subtitle_codecs_search,
            normalized.search_subtitle_codecs,
            use_fts=use_fts,
            fts_columns=("subtitle_codecs_search",),
            fts_parameter_prefix="subtitle_codecs_fts",
        )
    if normalized.search_subtitle_sources:
        query = _apply_subtitle_source_filter(query, subtitle_aggregates, normalized.search_subtitle_sources)

    return query
