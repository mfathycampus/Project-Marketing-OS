"""One heavy render at a time per worker process (Chromium / ffmpeg): a campaign video and a studio video
rendering together would fight over the server's two cores and memory."""
import threading

HEAVY = threading.Lock()
