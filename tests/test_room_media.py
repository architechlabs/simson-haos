"""SRTP against the published vectors, and SDP in the shapes the Simson voice server sends."""

import asyncio
import shutil
import struct
import subprocess

import pytest

from conftest import pure

srtp = pure("room.srtp")
sdp = pure("room.sdp")
media = pure("room.media")


def packet(sequence, payload=b"\xff" * 160, ssrc=0x1234):
    return struct.pack("!BBHII", 0x80, 0, sequence & 0xFFFF, sequence * 160 & 0xFFFFFFFF, ssrc) + payload


def test_key_derivation_matches_rfc_3711_appendix_b3():
    master = bytes.fromhex("E1F97A0D3E018BE0D64FA32C06DE4139" "0EC675AD498AFEEBB6960B3AABE6")
    assert srtp._derive(master, 0, 16).hex().upper() == "C61E7A93744F39EE10734AFE3FF7A087"
    assert srtp._derive(master, 2, 14).hex().upper() == "30CBBC08863D8C85D49DB34A9AE1"
    assert srtp._derive(master, 1, 20).hex().upper() == "CEBE321F6FF7716B6FD4AB49AF256A156D38BAA4"


def test_round_trip_survives_sequence_rollover_and_reordering():
    key = srtp.new_key()
    sender, receiver = srtp.Srtp(key), srtp.Srtp(key)
    packets = [packet(number) for number in range(65530, 65545)]
    sealed = [sender.protect(item) for item in packets]
    assert all(len(item) == len(plain) + 10 and item[12:172] != plain[12:] for item, plain in zip(sealed, packets))
    order = [0, 1, 2, 4, 3, 5, 7, 6, 8, 9, 10, 12, 11, 13, 14]
    assert [receiver.unprotect(sealed[i]) for i in order] == [packets[i] for i in order]


def test_forged_and_repeated_packets_are_refused():
    key = srtp.new_key()
    sender, receiver = srtp.Srtp(key), srtp.Srtp(key)
    sealed = sender.protect(packet(7))
    receiver.unprotect(sealed)
    with pytest.raises(ValueError):
        receiver.unprotect(sealed)
    with pytest.raises(ValueError):
        receiver.unprotect(sealed[:-1] + bytes([sealed[-1] ^ 1]))
    with pytest.raises(ValueError):
        srtp.Srtp(srtp.new_key()).unprotect(sender.protect(packet(8)))
    with pytest.raises(ValueError):
        receiver.unprotect(b"\x80")


def test_key_parameters_round_trip_and_ignore_the_lifetime():
    key = srtp.new_key()
    text = srtp.key_params(key)
    assert srtp.parse_key_params(text) == key == srtp.parse_key_params(text + "|2^31|1:1")
    for bad in ("inline:AAAA", "prompt:x"):
        with pytest.raises(ValueError):
            srtp.parse_key_params(bad)


def test_built_offer_is_read_back():
    key = srtp.new_key()
    body = sdp.build("192.0.2.4", 11, 1, [sdp.audio(4000, "198.51.100.7", key), sdp.video(4002, "198.51.100.7", key, direction="recvonly")])
    audio, video = sdp.parse(body)
    assert (audio.port, audio.address, audio.secure, audio.rtcp_mux) == (4000, "198.51.100.7", True, True)
    assert audio.payload("PCMU") == 0 and audio.crypto == [("1", key)]
    assert video.payload("H264") == 96 and video.direction == "recvonly"
    assert sdp.reverse(video.direction) == "sendonly" and sdp.reverse("sendrecv") == "sendrecv"


def test_offer_prefers_packetization_mode_one_and_skips_other_suites():
    text = ("v=0\r\no=- 1 1 IN IP4 203.0.113.1\r\ns=-\r\nc=IN IP4 203.0.113.1\r\nt=0 0\r\n"
            "m=audio 20000 RTP/SAVP 8 0\r\na=crypto:1 AEAD_AES_256_GCM_8 inline:AAAA\r\n"
            "m=video 20002 RTP/SAVP 99 100\r\na=rtpmap:99 H264/90000\r\na=rtpmap:100 H264/90000\r\n"
            "a=fmtp:100 profile-level-id=42e01f;packetization-mode=1\r\na=sendonly\r\n")
    audio, video = sdp.parse(text)
    assert audio.payload("PCMU") == 0 and audio.crypto == []
    assert video.payload("H264") == 100 and video.address == "203.0.113.1"
    assert b"m=video 0 " in sdp.build("192.0.2.4", 1, 1, [sdp.rejected(video)])
    with pytest.raises(ValueError):
        sdp.parse("hello")


def _rtp(sequence: int) -> bytes:
    return struct.pack("!BBHII", 0x80, 96, sequence & 0xFFFF, 0, 7) + b"picture"


def test_missing_packets_are_noticed_once_and_late_ones_are_not():
    port = media.RtpPort(lambda *_: None)
    port.remote = ("127.0.0.1", 4000)
    for sequence in (65534, 65535, 0, 1):
        port.datagram_received(_rtp(sequence), ("127.0.0.1", 4000))
    assert port.gaps == 0, "the counter wraps without a gap"
    port.datagram_received(_rtp(4), ("127.0.0.1", 4000))
    port.datagram_received(_rtp(3), ("127.0.0.1", 4000))
    port.datagram_received(_rtp(5), ("127.0.0.1", 4000))
    assert port.gaps == 1


def test_a_tv_starts_only_when_two_parts_are_complete(tmp_path):
    playlist = tmp_path / media.PLAYLIST
    assert not media.picture_ready(str(tmp_path))
    playlist.write_text("#EXTM3U\n#EXTINF:1.0,\n00000.ts\n")
    assert not media.picture_ready(str(tmp_path))
    playlist.write_text("#EXTM3U\n#EXTINF:1.0,\n00000.ts\n#EXTINF:1.0,\n00001.ts\n")
    assert media.picture_ready(str(tmp_path))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_picture_only_camera_writes_nothing_where_sound_is_read(tmp_path):
    clip = str(tmp_path / "clip.mp4")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=15", "-t", "1", clip], check=True)
    arguments = media.camera_arguments("ffmpeg", clip, video_port=media.free_udp_port(), audio=False)
    result = subprocess.run(arguments, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout == b"", "the engine plays this output as the room's microphone"


def test_a_full_hd_camera_is_reduced_cheaply():
    arguments = media.camera_arguments("ffmpeg", "rtsp://camera/main", video_port=5004, audio=True)
    picture = arguments[arguments.index("-vf") + 1]
    assert picture.startswith("fps=15,scale="), "frames that are thrown away must not be scaled first"
    assert arguments[arguments.index("libx264") + 1:][:2] == ["-threads", "2"], "one thread per core costs more than the picture does"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_full_hd_camera_arrives_as_small_h264(tmp_path):
    clip, received = str(tmp_path / "clip.mp4"), str(tmp_path / "received.h264")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=25", "-t", "4", "-g", "5", clip], check=True)  # Probing drops the start.
    arguments = media.camera_arguments("ffmpeg", clip, video_port=5004, audio=False)
    session = arguments.index("-sdp_file")  # Only an RTP output can be described.
    del arguments[session:session + 2]
    subprocess.run([*arguments[:arguments.index("-f")], "-f", "h264", received], check=True, timeout=60)
    shown = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=profile,width,height", "-of", "csv=p=0", received],
                           capture_output=True, text=True, check=True).stdout.strip()
    assert shown == "Constrained Baseline,960,540"


def test_the_tv_output_exists_only_for_a_tv():
    assert "hls" not in media.screen_arguments("ffmpeg", True)
    arguments = media.screen_arguments("ffmpeg", True, "/dev/shm/x")
    assert arguments[-1] == "/dev/shm/x/live.m3u8"
    assert arguments.count("aac") == 2 and "libx264" not in arguments


async def test_the_audio_clock_rests_without_a_call():
    ticker, ticks = media.Ticker(), []
    ticker.start()
    await asyncio.sleep(0.06)
    ticker.add(ticks.append)
    await asyncio.sleep(0.1)
    assert ticks[0] == 0 and 3 <= len(ticks) <= 8, "it starts at once, without catching up on the rest"
    ticker.remove(ticks.append)
    ticker.remove(ticks.append)
    seen = len(ticks)
    await asyncio.sleep(0.06)
    assert len(ticks) <= seen + 1
    assert not ticker._busy.is_set()
    ticker.stop()
