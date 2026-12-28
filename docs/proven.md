# What was proven

How do you know that these tests find anything? We chose 22 real changes of the past year, in
enigma2 of openATV, OpenWebif, AutoBouquetsMaker, satip-client, ofgwrite and aio-grab. A test
must fail on the version before such a change, and pass on the one after it. Otherwise it does
not count. How to run one yourself is in [the pc](pc.md#before-and-after-a-commit).

- **19 of the 22 are proven**, two of them also [on a receiver](#on-a-real-receiver).
- 1 was tested and not found, and 2 are not replayed; see [below](#not-proven).

All of them were run again on the pc or in a container on 23 December 2026, with the version of
that day.

## Proven

The number of a replay is that of the change. *Where* is the [kind of place](configuration.md#kinds-of-places).

| Function | Replay | Change | Where | Not proven by it |
|---|---|---|---|---|
| Settings | [t01](../replays/t01_saved_empty_setting.py) | enigma2 `102bb5737b` | pc | Whether the settings on a receiver are right after a restart |
| Settings | [t12](../replays/t12_lost_name_servers.py) | enigma2 `5700187e43` | image | Whether names are looked up at the chosen server; a real adapter with DHCP |
| Start | [t03](../replays/t03_no_skin_can_be_loaded.py) | enigma2 `a4a2f0a636` | pc | The emergency skin of an image; the test brings a small one of its own |
| Start | [t09](../replays/t09_cut_off_bouquet.py) | enigma2 `89daf8f345` | pc | How the file was cut off; the test writes it that way |
| Screens | [t02](../replays/t02_shutdown_menu_number_key.py) | enigma2 `e9cdbd4f9e` | pc | The remote control itself; the key goes in through enigma2 |
| Screens | [t04](../replays/t04_clear_timer_log.py) | enigma2 `96151a5c01` | pc | A timer that really records |
| Screens | [t10](../replays/t10_late_wifi_scan.py) | enigma2 `4d6030b297` | pc | A real Wi-Fi adapter, and `iw`: only `iwlist` is imitated |
| Pictures | [t08](../replays/t08_webp_colors.py) | enigma2 `d1762b8264` | pc | How the hardware of a receiver draws |
| Pictures | [t22](../replays/t22_alpha_test_gles.py) | enigma2 `9f5a0de4be` | pc | The OpenGL ES of a receiver; this is a program that calculates it |
| Files | [t07](../replays/t07_file_name_not_utf8.py) | enigma2 `fc0e2970f9` | pc | Playing such a file |
| Web interface | [t05](../replays/t05_empty_value_openwebif.py) | OpenWebif `14d72bec` | pc | The JavaScript in the page, which the commit changes too |
| Web interface | [t06](../replays/t06_typed_percent_sign.py) | OpenWebif `1153108c` | pc | The JavaScript in the page, which the commit changes too |
| Search | [t13](../replays/t13_sdt_idle_timeout.py) | AutoBouquetsMaker `bd9786c` | pc | A real network; the stream is made by the test |
| Search | [t14](../replays/t14_channel_numbers_dvb_t2.py) | enigma2 `aba2e45423` | pc | Reception of DVB-T2; the stream is made by the test |
| Recording | [t15](../replays/t15_recording_write_error.py) | enigma2 `3d4e5eb38e` | pc | A usb disk that is pulled out; a library lets writing fail |
| Boot slots | [t11](../replays/t11_multiboot_slot_scan.py) | enigma2 `825b2f3a12` | image | Real slots; copying files stands in for mounting |
| Standby and tv | [t16](../replays/t16_tv_stays_on.py) | enigma2 `205f1fdae0` | pc | What a tv does with the message, and the driver of a receiver |
| Tuner over the network | [t17](../replays/t17_satip_tune_timeout.py) | satip-client `f54c2d0` | satip-client | enigma2 and a picture; only what the program says to a driver that pretends |
| Writing an image | [t19](../replays/t19_usb_partition_names.py) | ofgwrite `76eefe7` | flash | A real disk, and the program as built for a receiver |

At the place `image` that was openATV 8.0.1 for the Vu+ Solo 4K, in a container. t02, t03 and t04
were also run there, and fail before and pass after in the same way.

## Not proven

| Number | Change | Why |
|---|---|---|
| t18 | enigma2 `0a361a0310`, no picture after going back to an encrypted channel | Not replayed: needs a receiver with a card |
| t20 | aio-grab `d738134`, wrong colors in a screenshot | Not replayed: needs a Dreambox DM900 or DM920 |
| [t21](../replays/t21_key_closes_screen.py) | enigma2, pull request 4184, a crash at some speeds of the keys | Tested on the pc in five versions, 45 rounds each; it never crashed. It was seen on a receiver, and the cause is still open |

[t11_on_a_receiver](../replays/t11_on_a_receiver.py) is written for real slots. It has not
been run.

## On a real receiver

Two of the changes were replayed on one, the Vu+ Solo 4K with openATV 8.0.1, on 23 December 2026.
Both fail before the change and pass after it, and their controls pass at both sides:

| Replay | Change | Not proven by it |
|---|---|---|
| [t10](../replays/t10_late_wifi_scan.py) | enigma2 `4d6030b297` | A real Wi-Fi adapter: `iwlist` is imitated there too |
| [t12_lost_name_servers_receiver](../replays/t12_lost_name_servers_receiver.py) | enigma2 `5700187e43` | A real start of the network: copies lie over its files |

Only the Python files of the change were replaced; the rest was that of the image.

Also done on that receiver: the safe examples, [tests that change something and put it
back](receiver.md#a-test-that-changes-something), [standby and parental control with a test
pin](receiver.md#standby), a build of our own, and [a start in a test image
and back](multiboot.md), also after a test that failed and after the test computer stopped halfway.

Nothing here says how a tuner, a driver, a picture on a tv, real standby or a front display
behaves. Tried without hardware only: [the HDMI picture](capture.md),
the plug and the serial console, [CEC and infrared](remote.md)
with an adapter, [a usb switch and the clock](recording.md), and
[services](services.md#who-can-reach-it) for a receiver. Writing an image to a receiver
[does not exist](flash.md#a-real-receiver).
