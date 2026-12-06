"""Clipping a live stream while it is still live (Twitch and Kick).

Paste a channel link (kick.com/name, twitch.tv/name): the app waits until the channel goes live,
records it on this computer, and every few minutes picks and renders the best moments of the
newest part, so clips are ready to post while the streamer is still on.

- links:    which links are live channels
- stream:   is the channel live, and where its video comes from (yt-dlp)
- recorder: records the stream into one growing source video, picks up again after a drop
- chat:     live chat messages (Twitch IRC, Kick websocket) as a "chat is reacting" signal
The job side (chunks, picking, rendering) is worker/live.py.
"""
from .links import live_target  # noqa: F401
