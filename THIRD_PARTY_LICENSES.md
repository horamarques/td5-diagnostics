# Third-party material

The MIT licence in `LICENSE` covers this project's own code. It does not cover
the material below, which stays under its own terms.

## Td5 fault names and SLABS vehicle data (CC BY-SA 4.0)

The fault names in `engineFaultDescriptions` in `web/app.js` are a Portuguese
translation of the Td5 fault table by the discovery2-diag contributors:
https://github.com/openostler/ostler-pack-lr-d2

Changes: translated to Portuguese and reformatted as a JavaScript object.
The translated table is licensed under Creative Commons
Attribution-ShareAlike 4.0 International (CC BY-SA 4.0):
https://creativecommons.org/licenses/by-sa/4.0/

The SLABS identifiers, scales and fault bits in `td5_slabs.py` and `docs/sls.md`
come from `references/slabs` in the same repository, under the same licence.

## td5keygen (BSD 2-Clause)

`diagnostic_key` in `td5_usb.py` follows the algorithm published in
https://github.com/pajacobson/td5keygen

BSD 2-Clause License

Copyright (c) 2017, paul@discotd5.com
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
