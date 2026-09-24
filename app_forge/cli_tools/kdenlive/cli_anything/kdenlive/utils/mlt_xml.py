"""Kdenlive CLI - MLT XML generation/parsing helpers and timecode conversions."""

import json
import base64
import re
import xml.etree.ElementTree as ET
import uuid
from typing import Dict, Any, Optional


def xml_escape(s: str) -> str:
    """Escape special characters for XML."""
    s = s.replace("&", "&amp;")
    s = s.replace("<", "&lt;")
    s = s.replace(">", "&gt;")
    s = s.replace('"', "&quot;")
    s = s.replace("'", "&apos;")
    return s


def seconds_to_timecode(seconds: float) -> str:
    """Convert seconds (float) to HH:MM:SS.mmm timecode string."""
    if seconds < 0:
        raise ValueError(f"Seconds must be non-negative: {seconds}")
    hours = int(seconds // 3600)
    remainder = seconds - hours * 3600
    minutes = int(remainder // 60)
    remainder = remainder - minutes * 60
    secs = int(remainder)
    millis = int(round((remainder - secs) * 1000))
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def timecode_to_seconds(tc: str) -> float:
    """Convert HH:MM:SS.mmm timecode to seconds (float).

    Also accepts plain float strings.
    """
    # Try plain float first
    try:
        return float(tc)
    except ValueError:
        pass

    pattern = r'^(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?$'
    m = re.match(pattern, tc)
    if not m:
        raise ValueError(f"Invalid timecode format: {tc}. Expected HH:MM:SS.mmm or seconds.")
    hours = int(m.group(1))
    minutes = int(m.group(2))
    secs = int(m.group(3))
    millis = int(m.group(4)) if m.group(4) else 0
    # Pad millis to 3 digits
    millis_str = m.group(4) if m.group(4) else "0"
    millis = int(millis_str.ljust(3, '0'))
    return hours * 3600 + minutes * 60 + secs + millis / 1000.0


def seconds_to_frames(seconds: float, fps_num: int = 30, fps_den: int = 1) -> int:
    """Convert seconds to frame count."""
    fps = fps_num / max(fps_den, 1)
    return int(round(seconds * fps))


def frames_to_seconds(frames: int, fps_num: int = 30, fps_den: int = 1) -> float:
    """Convert frame count to seconds."""
    fps = fps_num / max(fps_den, 1)
    return frames / fps


def _indent(text: str, level: int) -> str:
    """Indent text by level."""
    prefix = "  " * level
    return prefix + text


def build_mlt_xml(project: Dict[str, Any]) -> str:
    """Build a complete MLT XML document from a project dictionary.

    Generates valid MLT XML with Kdenlive metadata, suitable for
    opening in Kdenlive or processing with melt.
    """
    profile = project.get("profile", {})
    width = profile.get("width", 1920)
    height = profile.get("height", 1080)
    fps_num = profile.get("fps_num", 30)
    fps_den = profile.get("fps_den", 1)
    progressive = profile.get("progressive", True)
    dar_num = profile.get("dar_num", 16)
    dar_den = profile.get("dar_den", 9)
    tracks = project.get("tracks", [])
    bin_clips = project.get("bin", [])
    max_duration = _project_duration(project)
    max_duration_frames = max(seconds_to_frames(max_duration, fps_num, fps_den), 1)

    # Calculate SAR (sample aspect ratio)
    sar_num = dar_num * height
    sar_den = dar_den * width

    lines = []
    lines.append('<?xml version="1.0" encoding="utf-8"?>')
    state_json = json.dumps(project, ensure_ascii=False, sort_keys=True, default=str)
    state_b64 = base64.b64encode(state_json.encode("utf-8")).decode("ascii")
    lines.append(f'<!-- cli-anything-project-json:{state_b64} -->')
    lines.append('<mlt LC_NUMERIC="C" version="7.0.0" '
                 f'title="{xml_escape(project.get("name", "untitled"))}" '
                 'producer="maintractor">')

    # Profile
    lines.append(f'  <profile description="{xml_escape(profile.get("name", "custom"))}" '
                 f'width="{width}" height="{height}" '
                 f'progressive="{1 if progressive else 0}" '
                 f'sample_aspect_num="{sar_num}" sample_aspect_den="{sar_den}" '
                 f'display_aspect_num="{dar_num}" display_aspect_den="{dar_den}" '
                 f'frame_rate_num="{fps_num}" frame_rate_den="{fps_den}" '
                 f'colorspace="709"/>')

    # Kdenlive projects usually include a black color producer and a main_bin
    # playlist with document metadata. Without a valid root producer and these
    # project-level structures, Kdenlive opens the XML as an invalid project.
    lines.append(f'  <producer id="black" in="0" out="{max(max_duration_frames - 1, 0)}">')
    lines.append(f'    <property name="length">{max_duration_frames}</property>')
    lines.append('    <property name="eof">pause</property>')
    lines.append('    <property name="resource">black</property>')
    lines.append('    <property name="aspect_ratio">1</property>')
    lines.append('    <property name="mlt_service">color</property>')
    lines.append('    <property name="mlt_image_format">rgba</property>')
    lines.append('    <property name="set.test_audio">0</property>')
    lines.append('  </producer>')

    # Producers from bin
    for clip in bin_clips:
        clip_id = xml_escape(clip["id"])
        source = xml_escape(clip.get("source", ""))
        duration_frames = seconds_to_frames(clip.get("duration", 0), fps_num, fps_den)
        type_attr = ' type="6"' if clip.get("type") == "title" else ""
        lines.append(f'  <producer id="{clip_id}"{type_attr} in="0" out="{max(duration_frames - 1, 0)}">')
        lines.append(f'    <property name="length">{duration_frames}</property>')
        lines.append('    <property name="eof">pause</property>')
        lines.append(f'    <property name="resource">{source}</property>')
        lines.append(f'    <property name="mlt_service">{xml_escape(_clip_mlt_service(clip.get("type", "video")))}</property>')
        lines.append('    <property name="seekable">1</property>')
        if clip.get("type") == "title":
            lines.append('    <property name="audio_index">-1</property>')
            lines.append('    <property name="video_index">0</property>')
            lines.append('    <property name="set.test_audio">0</property>')
            lines.append(f'    <property name="xmldata">{xml_escape(_title_xmldata(clip, width, height))}</property>')
        else:
            lines.append('    <property name="audio_index">1</property>')
            lines.append('    <property name="video_index">0</property>')
        lines.append(f'    <property name="kdenlive:clipname">{xml_escape(clip.get("name", ""))}</property>')
        lines.append(f'    <property name="kdenlive:clip_type">{_clip_type_num(clip.get("type", "video"))}</property>')
        lines.append('    <property name="kdenlive:folderid">-1</property>')
        lines.append(f'    <property name="kdenlive:id">{clip_id}</property>')
        lines.append('  </producer>')

    lines.append('  <playlist id="main_bin">')
    lines.append('    <property name="xml_retain">1</property>')
    for name, value in _kdenlive_docproperties(project, max_duration_frames).items():
        lines.append(f'    <property name="kdenlive:docproperties.{xml_escape(name)}">{xml_escape(str(value))}</property>')
    for clip in bin_clips:
        clip_id = xml_escape(clip["id"])
        lines.append(f'    <entry in="0" out="0" producer="{clip_id}"/>')
    lines.append('  </playlist>')

    # Playlists for each track
    for track in tracks:
        track_id = f"playlist{track['id']}"
        lines.append(f'  <playlist id="{xml_escape(track_id)}">')
        lines.append(f'    <property name="kdenlive:track_name">{xml_escape(track.get("name", ""))}</property>')
        lines.append(f'    <property name="kdenlive:trackheight">{track.get("height", 70)}</property>')
        if track.get("type", "video") == "audio":
            lines.append('    <property name="kdenlive:audio_track">1</property>')

        hide_val = ""
        if track.get("mute", False) and track.get("hide", False):
            hide_val = "both"
        elif track.get("mute", False):
            hide_val = "audio"
        elif track.get("hide", False):
            hide_val = "video"
        if hide_val:
            lines.append(f'    <property name="hide">{hide_val}</property>')

        prev_end = 0.0
        for clip_entry in track.get("clips", []):
            pos = clip_entry.get("position", 0.0)
            # Insert blank for gap
            gap = pos - prev_end
            if gap > 0.001:
                gap_frames = seconds_to_frames(gap, fps_num, fps_den)
                lines.append(f'    <blank length="{gap_frames}"/>')

            in_frames = seconds_to_frames(clip_entry.get("in", 0), fps_num, fps_den)
            out_frames = seconds_to_frames(clip_entry.get("out", 0), fps_num, fps_den)
            clip_ref = xml_escape(clip_entry.get("clip_id", ""))
            lines.append(f'    <entry producer="{clip_ref}" in="{in_frames}" out="{max(out_frames - 1, 0)}">')

            # Filters on this clip entry
            for filt in clip_entry.get("filters", []):
                mlt_svc = xml_escape(filt.get("mlt_service", ""))
                lines.append(f'      <filter mlt_service="{mlt_svc}">')
                lines.append(f'        <property name="kdenlive:filter_name">{xml_escape(filt.get("name", ""))}</property>')
                for pk, pv in filt.get("params", {}).items():
                    lines.append(f'        <property name="{xml_escape(pk)}">{xml_escape(str(pv))}</property>')
                lines.append('      </filter>')

            lines.append('    </entry>')
            clip_dur = clip_entry.get("out", 0) - clip_entry.get("in", 0)
            prev_end = pos + clip_dur

        lines.append('  </playlist>')

    # Tractor (main timeline)
    lines.append(f'  <tractor id="maintractor" in="0" out="{max(max_duration_frames - 1, 0)}">')
    lines.append('    <property name="kdenlive:projectTractor">1</property>')
    lines.append('    <property name="kdenlive:trackheight">70</property>')
    for track in tracks:
        track_id = f"playlist{track['id']}"
        lines.append(f'    <track producer="{xml_escape(track_id)}"/>')

    # Transitions
    for trans in project.get("transitions", []):
        mlt_svc = xml_escape(trans.get("mlt_service", ""))
        pos_frames = seconds_to_frames(trans.get("position", 0), fps_num, fps_den)
        dur_frames = seconds_to_frames(trans.get("duration", 1), fps_num, fps_den)
        # Find track indices
        a_idx = _track_index(tracks, trans["track_a"])
        b_idx = _track_index(tracks, trans["track_b"])
        lines.append(f'    <transition mlt_service="{mlt_svc}" '
                     f'in="{pos_frames}" out="{pos_frames + dur_frames}" '
                     f'a_track="{a_idx}" b_track="{b_idx}">')
        for pk, pv in trans.get("params", {}).items():
            if pk in ("duration",):
                continue  # duration already encoded in in/out
            lines.append(f'      <property name="{xml_escape(pk)}">{xml_escape(str(pv))}</property>')
        lines.append('    </transition>')

    lines.append('  </tractor>')

    # Guides as Kdenlive metadata
    guides = project.get("guides", [])
    if guides:
        lines.append('  <kdenlivedoc>')
        for g in guides:
            pos_frames = seconds_to_frames(g["position"], fps_num, fps_den)
            lines.append(f'    <guide pos="{pos_frames}" '
                         f'comment="{xml_escape(g.get("label", ""))}" '
                         f'type="{xml_escape(g.get("type", "default"))}"/>')
        lines.append('  </kdenlivedoc>')

    lines.append('</mlt>')
    return '\n'.join(lines)


def parse_mlt_xml(xml_text: str) -> Dict[str, Any]:
    """Parse a Kdenlive/MLT XML document into the CLI project dictionary.

    Files generated by this CLI contain an embedded JSON project state for
    lossless round-tripping. For ordinary MLT XML, this falls back to parsing
    the subset used by Kdenlive timelines: profile, producers, playlists,
    entries, filters, transitions, and guides.
    """
    embedded = _embedded_project_json(xml_text)
    root = ET.fromstring(xml_text)

    if not embedded:
        embedded = _property_text(root, "cli-anything:project_json")
    if not embedded:
        main_bin = root.find(".//playlist[@id='main_bin']")
        embedded = _property_text(main_bin, "cli-anything:project_json") if main_bin is not None else None
    if embedded:
        project = json.loads(embedded)
        if "version" in project and "profile" in project:
            return project

    profile_el = root.find("profile")
    profile = _parse_profile(profile_el)
    fps_num = profile.get("fps_num", 30)
    fps_den = profile.get("fps_den", 1)

    producers = _parse_producers(root, fps_num, fps_den)
    tracks = _parse_tracks(root, fps_num, fps_den)
    transitions = _parse_transitions(root, tracks, fps_num, fps_den)
    guides = _parse_guides(root, fps_num, fps_den)

    return {
        "version": "1.0",
        "name": root.attrib.get("title") or "untitled",
        "profile": profile,
        "bin": producers,
        "tracks": tracks,
        "transitions": transitions,
        "guides": guides,
        "metadata": {
            "software": "kdenlive-cli 1.0",
            "source": "parsed-kdenlive-xml",
        },
    }


def _embedded_project_json(xml_text: str) -> Optional[str]:
    match = re.search(r"<!--\s*cli-anything-project-json:([A-Za-z0-9+/=]+)\s*-->", xml_text)
    if not match:
        return None
    try:
        return base64.b64decode(match.group(1)).decode("utf-8")
    except Exception:
        return None


def _property_text(parent: ET.Element, name: str) -> Optional[str]:
    for prop in parent.findall("property"):
        if prop.attrib.get("name") == name:
            return prop.text or ""
    return None


def _parse_profile(profile_el: Optional[ET.Element]) -> Dict[str, Any]:
    if profile_el is None:
        return {
            "name": "custom",
            "width": 1920,
            "height": 1080,
            "fps_num": 30,
            "fps_den": 1,
            "progressive": True,
            "dar_num": 16,
            "dar_den": 9,
        }
    return {
        "name": profile_el.attrib.get("description") or "custom",
        "width": _int_attr(profile_el, "width", 1920),
        "height": _int_attr(profile_el, "height", 1080),
        "fps_num": _int_attr(profile_el, "frame_rate_num", 30),
        "fps_den": _int_attr(profile_el, "frame_rate_den", 1),
        "progressive": profile_el.attrib.get("progressive", "1") != "0",
        "dar_num": _int_attr(profile_el, "display_aspect_num", 16),
        "dar_den": _int_attr(profile_el, "display_aspect_den", 9),
    }


def _parse_producers(root: ET.Element, fps_num: int, fps_den: int) -> list:
    clips = []
    for producer in root.findall("producer"):
        clip_id = producer.attrib.get("id") or f"clip{len(clips)}"
        if clip_id == "black":
            continue
        resource = _property_text(producer, "resource") or ""
        length = _property_text(producer, "length")
        duration = frames_to_seconds(int(float(length)), fps_num, fps_den) if length else 0.0
        if not duration:
            duration = frames_to_seconds(_int_attr(producer, "out", 0) + 1, fps_num, fps_den)
        clips.append({
            "id": clip_id,
            "name": _property_text(producer, "kdenlive:clipname") or clip_id,
            "source": resource,
            "duration": duration,
            "type": _clip_type_name(_property_text(producer, "kdenlive:clip_type") or "0"),
        })
    return clips


def _parse_tracks(root: ET.Element, fps_num: int, fps_den: int) -> list:
    tracks = []
    playlist_ids = _tractor_playlist_ids(root)
    playlists = {pl.attrib.get("id", ""): pl for pl in root.findall("playlist")}
    ordered_ids = playlist_ids or list(playlists.keys())

    for idx, playlist_id in enumerate(ordered_ids):
        playlist = playlists.get(playlist_id)
        if playlist is None:
            continue
        track_id = _playlist_numeric_id(playlist_id, idx)
        hide_val = _property_text(playlist, "hide") or ""
        position = 0.0
        clips = []
        for child in list(playlist):
            if child.tag == "blank":
                position += frames_to_seconds(_int_attr(child, "length", 0), fps_num, fps_den)
                continue
            if child.tag != "entry":
                continue
            in_seconds = frames_to_seconds(_int_attr(child, "in", 0), fps_num, fps_den)
            out_seconds = frames_to_seconds(_int_attr(child, "out", 0) + 1, fps_num, fps_den)
            clips.append({
                "clip_id": child.attrib.get("producer", ""),
                "in": in_seconds,
                "out": out_seconds,
                "position": position,
                "filters": _parse_filters(child),
            })
            position += max(out_seconds - in_seconds, 0.0)
        tracks.append({
            "id": track_id,
            "name": _property_text(playlist, "kdenlive:track_name") or f"V{idx + 1}",
            "type": "video",
            "mute": hide_val in ("audio", "both"),
            "hide": hide_val in ("video", "both"),
            "locked": False,
            "clips": clips,
        })
    return tracks


def _parse_filters(entry: ET.Element) -> list:
    filters = []
    for filt in entry.findall("filter"):
        params = {}
        name = ""
        for prop in filt.findall("property"):
            prop_name = prop.attrib.get("name") or ""
            if prop_name == "kdenlive:filter_name":
                name = prop.text or ""
            elif prop_name:
                params[prop_name] = prop.text or ""
        filters.append({
            "name": name or filt.attrib.get("mlt_service", ""),
            "mlt_service": filt.attrib.get("mlt_service", ""),
            "params": params,
        })
    return filters


def _parse_transitions(root: ET.Element, tracks: list, fps_num: int, fps_den: int) -> list:
    result = []
    track_ids = [t.get("id", idx) for idx, t in enumerate(tracks)]
    tractor = root.find("tractor")
    if tractor is None:
        return result
    for trans in tractor.findall("transition"):
        in_frame = _int_attr(trans, "in", 0)
        out_frame = _int_attr(trans, "out", in_frame)
        params = {
            prop.attrib.get("name", ""): prop.text or ""
            for prop in trans.findall("property")
            if prop.attrib.get("name")
        }
        a_idx = _int_attr(trans, "a_track", 0)
        b_idx = _int_attr(trans, "b_track", 0)
        result.append({
            "mlt_service": trans.attrib.get("mlt_service", ""),
            "position": frames_to_seconds(in_frame, fps_num, fps_den),
            "duration": frames_to_seconds(max(out_frame - in_frame, 0), fps_num, fps_den),
            "track_a": track_ids[a_idx] if a_idx < len(track_ids) else 0,
            "track_b": track_ids[b_idx] if b_idx < len(track_ids) else 0,
            "params": params,
        })
    return result


def _parse_guides(root: ET.Element, fps_num: int, fps_den: int) -> list:
    guides = []
    doc = root.find("kdenlivedoc")
    if doc is None:
        return guides
    for guide in doc.findall("guide"):
        guides.append({
            "position": frames_to_seconds(_int_attr(guide, "pos", 0), fps_num, fps_den),
            "label": guide.attrib.get("comment", ""),
            "type": guide.attrib.get("type", "default"),
        })
    return guides


def _tractor_playlist_ids(root: ET.Element) -> list:
    tractor = root.find("tractor")
    if tractor is None:
        return []
    return [track.attrib.get("producer", "") for track in tractor.findall("track") if track.attrib.get("producer")]


def _playlist_numeric_id(playlist_id: str, fallback: int) -> int:
    match = re.search(r"(\d+)$", playlist_id or "")
    return int(match.group(1)) if match else fallback


def _int_attr(el: ET.Element, name: str, default: int) -> int:
    try:
        return int(float(el.attrib.get(name, default)))
    except (TypeError, ValueError):
        return default


def _clip_type_num(clip_type: str) -> int:
    """Convert clip type string to Kdenlive type number."""
    mapping = {
        "video": 0,
        "audio": 1,
        "image": 2,
        "color": 3,
        "title": 4,
    }
    return mapping.get(clip_type, 0)


def _clip_mlt_service(clip_type: str) -> str:
    mapping = {
        "video": "avformat-novalidate",
        "audio": "avformat-novalidate",
        "image": "qimage",
        "color": "color",
        "title": "kdenlivetitle",
    }
    return mapping.get(clip_type, "avformat-novalidate")


def _title_xmldata(clip: Dict[str, Any], width: int, height: int) -> str:
    text = str(clip.get("title_text") or clip.get("name") or "Lower Third")
    font_size = max(22, int(height * 0.07))
    box_h = max(font_size + 18, int(height * 0.14))
    box_w = max(1, width - 80)
    box_y = max(0, height - box_h - 30)
    text_y = box_y + max(6, int((box_h - font_size) / 2) - 2)
    return (
        f'<kdenlivetitle width="{width}" height="{height}" LC_NUMERIC="C">'
        '<item type="QGraphicsRectItem" z-index="0">'
        f'<position x="30" y="{box_y}">'
        '<transform>1,0,0,0,1,0,0,0,1</transform>'
        '</position>'
        f'<content rect="0,0,{width - 60},{box_h}" pencolor="0,0,0,0" penwidth="0" brushcolor="0,0,0,150"/>'
        '</item>'
        '<item type="QGraphicsTextItem" z-index="1">'
        f'<position x="40" y="{text_y}">'
        '<transform>1,0,0,0,1,0,0,0,1</transform>'
        '</position>'
        f'<content font="DejaVu Sans" font-weight="75" font-pixel-size="{font_size}" '
        'font-italic="0" font-underline="0" letter-spacing="0" '
        'font-color="255,255,255,255" font-outline="2" font-outline-color="0,0,0,220" '
        f'box-width="{box_w}" box-height="{box_h}" alignment="1" shadow="0;0;0;0;0">{xml_escape(text)}</content>'
        '</item>'
        '<background color="0,0,0,0"/>'
        '</kdenlivetitle>'
    )


def _clip_type_name(clip_type: str) -> str:
    """Convert Kdenlive clip type number to CLI clip type string."""
    mapping = {
        "0": "video",
        "1": "audio",
        "2": "image",
        "3": "color",
        "4": "title",
    }
    return mapping.get(str(clip_type), "video")


def _project_duration(project: Dict[str, Any]) -> float:
    duration = 0.0
    for clip in project.get("bin", []):
        duration = max(duration, float(clip.get("duration") or 0.0))
    for track in project.get("tracks", []):
        for clip in track.get("clips", []):
            clip_duration = max(float(clip.get("out") or 0.0) - float(clip.get("in") or 0.0), 0.0)
            duration = max(duration, float(clip.get("position") or 0.0) + clip_duration)
    return duration or 1.0


def _kdenlive_docproperties(project: Dict[str, Any], duration_frames: int) -> Dict[str, Any]:
    metadata = project.get("metadata", {})
    profile = project.get("profile", {})
    return {
        "version": "1.04",
        "profile": profile.get("name", "custom"),
        "documentid": metadata.get("documentid") or str(uuid.uuid4()),
        "position": 0,
        "zonein": 0,
        "zoneout": max(duration_frames - 1, 0),
        "activeTrack": max(len(project.get("tracks", [])) - 1, 0),
        "audioChannels": 2,
        "enableproxy": 0,
        "generateproxy": 0,
        "generateimageproxy": 0,
        "proxyextension": "mp4",
        "previewextension": "mp4",
        "zoom": 8,
        "verticalzoom": 1,
    }


def _track_index(tracks: list, track_id: int) -> int:
    """Find 0-based index of track by ID."""
    for i, t in enumerate(tracks):
        if t["id"] == track_id:
            return i
    return 0
