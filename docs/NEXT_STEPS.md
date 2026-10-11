# DapSync — Resume Notes

Last updated: 2026-10-08.

## Where we are
- **SPEC v2.4** is the design: playlists become albums, there is no covers folder,
  and the build decisions are in Appendix B ("Build:" rows).
- **The build is done and tested end to end** against a 2 GB exFAT card image that
  udisks loop-mounted like the V1 (SPEC §11 #6–7):
  - Backend: `app/dapsync/`.
  - UI: `app/dapsync/web/`, plain HTML/CSS/JS in the §9.1 art direction.
  - Docker: `Dockerfile`, `docker-compose.yml`, `deploy/entrypoint.sh`.
  - Docs: `docs/` (this file, SPEC, Google Cloud setup); design files in `design/`.
  - Tests: `tests/`, 26 passing, including 5 regressions from the code review. The README shows how to run them.
- **UI art direction (user, repeated at build start):**
  - red/paper colors and halftone dot screentones
  - hard solid colors, **no glow or gradients**
  - retro-futuristic
  - the DapSync logo
- The real instance is started with `docker compose up -d --build` and serves
  http://127.0.0.1:8484. It has a fresh login state; the user connects YouTube
  in the UI.

## User to-do
1. Make the YouTube playlists public or unlisted, so their custom covers are used.
2. Optional: install the polkit rule so DapSync can mount and power off the V1
   (README step 5). Without it, mount the card from the file manager.
3. Log in to YouTube in the UI.

## Latest (2026-10-08)
- The first real sync is done: 1,030 files, audited clean (SPEC §11 #8). Eject on
  the real V1 works (unmount only, no polkit rule).
- Waiting on the user:
  - What the V1's Album view shows.
  - Both decisions taken and built (SPEC §4.3 looser match, §6.3 summary
    duplicates); 26 tests pass. The looser-match review is open in the app with
    9 candidates for the user to tick.

## Next steps, in order
1. **Real V1 test** (2026-10-08: detection confirmed, the app showed `V1 FOUND — MOUNT`):
   - Detection shows `V1 FOUND — MOUNT`. Check udisks Vendor/Model strings
     against `device.py` and the polkit rule.
   - Mount: needs the polkit rule, otherwise use the file manager.
2. ~~Delete the spike test files on the card~~ (done 2026-10-08 with the user's OK;
   only the V1's `.temp/` and `playlist_data/` are left).
3. **Register the card**, then run the **first real sync** (~5.2 GB with video
   playlists unticked).
4. On the V1, the user checks Music → Album: one album per playlist,
   newest-first, covers shown.
5. Eject from the UI, and check whether power-off works with the rule.

## Notes
- This shell session predates the user's `docker` group membership. Until they
  log in again, run Docker as `sg docker -c '…'`.
- Spike scripts and test artifacts live in the session scratchpad (throwaway).
