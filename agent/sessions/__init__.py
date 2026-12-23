"""Hosting live sessions (cloud gaming, workstations) on this machine.

    profiles.py  what this machine's owner allows to be launched
    launcher.py  starting that application and proving it is gone afterwards
    stream.py    the media process: capture, encode, WebRTC (runs separately)
    controls.py  what a remote player may press, and pressing it
    host.py      one session from claim to clean-up

The media stack is GStreamer, an established engine, as ADR 0002 asks. It is an
optional install (agent/requirements-sessions.txt). Without it this machine
reports no launch profiles and is never offered a session.
"""
