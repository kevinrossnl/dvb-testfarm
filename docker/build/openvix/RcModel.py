# SPDX-License-Identifier: GPL-2.0-or-later
"""A stand-in. The image of OpenViX takes this file from outside the source of enigma2."""


class RcModel:
    def getRcFolder(self):
        return "dmm1"


rc_model = RcModel()
