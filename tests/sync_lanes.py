"""For tests that check WHAT a device shows or when its timers fire, not threading: every
DeviceLane runs its job at once, on the caller's thread, and answers at once. Their fake devices
then see each write the moment the app sends it, as before the lanes existed.

The lanes themselves (background threads, order, replacing screens, max_age, one stuck device
not holding up the others) are checked in test_device_lane.py, test_printer_lane.py,
test_display_lane.py and test_setup_lanes.py, which do NOT use this.

    import sync_lanes; sync_lanes.install(pos)      # after loading the app, before POSApp(root)
"""


def install(pos):
    class SyncLane(pos.DeviceLane):
        def run(self, fn, *args, done=None, replace=None, max_age=None):
            if self.closed:
                return
            try:
                result, error = fn(*args), None
            except Exception as e:
                result, error = None, e
            if done is not None:
                done(result, error)

    pos.DeviceLane = SyncLane
    return SyncLane
