"""Variables read by the probe's per-frame FAST LANE (tools/reference/webbed_probe.py).

Shared with the offline mock (autoref/mock.py) so it models exactly what live rows contain. Anything not listed
here is ABSENT from fast-lane rows unless registered at run time with Recorder.require() (e.g. the aim pair
discovered by -AimScan). Full-instance reads (LiveProvider.all_vars) are not limited by these lists.
"""
PLAYER_VARS = ['ground', 'webwalk', 'attached', 'grapple', 'weave', 'retract', 'in_water', 'riding_skateboard',
               'jump_allowed', 'jump_buffered', 'landed', 'freefall', 'slipping', 'ground_angle', 'foot_mode',
               'locked', 'parachute', 'webshot_node', 'pull_target', 'tilt',
               # web shot / grapple state (oPlayer_Step_0 L183-L260, L624-L729, L912-L916)
               'gx', 'gy', 'gh', 'gv', 'sx', 'sy', 'ox', 'oy', 'odir', 'odist', 'adir', 'adist', 'slack',
               'webshot_timer', 'weave_base', 'crosshair_tx', 'crosshair_ty', 'platform_target',
               # relative-mouse aim point (found live by -AimScan 2026-10-11, verified against io.aimdir)
               'aimx', 'aimy']
IO_VARS = ['hm', 'vm', 'mvdir', 'jmp', 'jmp_held', 'grapple', 'grapple_pressed', 'grapple_released', 'weave',
           'weave_pressed', 'weave_released', 'retract', 'mouse_1', 'mouse_1_pressed', 'mouse_1_released',
           'interact', 'interact_held', 'aimx', 'aimy', 'mvmag']
