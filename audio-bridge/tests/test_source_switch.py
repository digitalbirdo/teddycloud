import struct

from teddy_audio_bridge import pcm
from teddy_audio_bridge.player import SWITCH_IDLE_S, Player


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def audio(value, ms=20):
    return struct.pack("<hh", value, value) * (pcm.RATE * ms // 1000)


def silence(ms=20):
    return bytes(pcm.ms_to_bytes(ms))


def tick(p):
    r = p.subscribe()
    p.tick()
    out = r.get_nowait()
    r.close()
    return out


def test_single_source_plays():
    p = Player("p", "P", clock=Clock())
    p.write(audio(1), source="airplay")
    assert tick(p) == audio(1)
    assert p.stats.active_source == "airplay"


def test_new_source_mutes_old_one():
    clock = Clock()
    p = Player("p", "P", clock=clock)
    p.write(audio(1), source="sendspin")
    clock.t += 0.02
    p.write(audio(2), source="airplay")  # starts while sendspin keeps going
    clock.t += 0.02
    p.write(audio(1), source="sendspin")
    assert p.stats.active_source == "airplay"
    assert tick(p) == audio(2)  # sendspin's buffered audio was dropped at the switch
    assert p.stats.muted_bytes == len(audio(1))


def test_muted_source_does_not_take_back_while_new_one_plays():
    clock = Clock()
    p = Player("p", "P", clock=clock)
    for _ in range(3):
        p.write(audio(1), source="sendspin")
        clock.t += 0.02
    p.write(audio(2), source="airplay")
    for _ in range(50):  # both keep sending for a second
        clock.t += 0.02
        p.write(audio(1), source="sendspin")
        p.write(audio(2), source="airplay")
    assert p.stats.active_source == "airplay"


def test_old_source_takes_over_when_new_one_goes_quiet():
    clock = Clock()
    p = Player("p", "P", clock=clock)
    p.write(audio(1), source="sendspin")
    clock.t += 0.02
    p.write(audio(2), source="airplay")
    clock.t += SWITCH_IDLE_S + 0.1  # airplay stopped, sendspin still playing
    p.write(audio(1), source="sendspin")
    assert p.stats.active_source == "sendspin"


def test_silence_neither_takes_over_nor_holds():
    clock = Clock()
    p = Player("p", "P", clock=clock)
    p.write(audio(1), source="sendspin")
    clock.t += 0.02
    p.write(silence(), source="airplay")  # a connected but paused AirPlay sender
    assert p.stats.active_source == "sendspin"
    clock.t += 0.02
    p.write(audio(2), source="airplay")
    assert p.stats.active_source == "airplay"
    for _ in range(int(SWITCH_IDLE_S / 0.02) + 10):  # airplay paused, only silence
        clock.t += 0.02
        p.write(silence(), source="airplay")
    p.write(audio(1), source="sendspin")
    assert p.stats.active_source == "sendspin"


def test_default_source_still_works():
    p = Player("p", "P", clock=Clock())
    p.write(audio(3))
    assert tick(p) == audio(3)
