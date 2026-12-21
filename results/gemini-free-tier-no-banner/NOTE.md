# Why this run is kept

This is the real-model (Gemini free tier) run from BEFORE I added a visible "Done: ..." banner to the test app.
With only tiny text confirming a click, the plain sequential loop kept re-clicking the same button until it timed out
(its success rate and wrong-click count here come from that, not from any real advantage of the other setups).
That was a fairness bug in my benchmark, not a result about the architecture. The numbers to use are in `../gemini/`.
It is kept because it shows a real failure mode of "look again and repeat" loops when nothing on screen confirms success.
