#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Report what the host CPU has and how xnulinux covers what it lacks. Nothing here has to be configured by hand:
# every row below is decided by the machine itself (kernel at load, or at the first undefined instruction).
#
#   PAC (FEAT_PAuth)   native when the CPU has it; else fki reports it and xnu.ko rewrites PAC instructions to identity
#                      operations at load (pacnull.h); user binaries on the disk are rewritten the same way (pacdisk)
#   FRINTTS/SHA3/SHA512/FlagM/LRCPC2/JSCVT/LDRAA
#                      native when the CPU has it (the instruction never traps); else XNU's EL0 undefined-instruction
#                      handler emulates it (osfmk/arm64/sleh.c, patches 0019/0025/0026), logged once per boot
#   CPUS=auto          XNU CPUs = half the host's, 2..8 (the rest stay for Linux's I/O, display and GPU threads)
#
# Usage: xnulinux-hostcaps.sh            human readable table
#        xnulinux-hostcaps.sh --env      shell assignments (HOST_NCPU, HOST_PAC, ..., AUTO_CPUS) for sourcing
set -u
F=$(grep -m1 -E '^(Features|flags)' /proc/cpuinfo | cut -d: -f2)
has() { case " $F " in *" $1 "*) return 0;; esac; return 1; }
any() { for f in "$@"; do has "$f" && return 0; done; return 1; }
NCPU=$(nproc --all); MEM_MB=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
PART=$(grep -m1 'CPU part' /proc/cpuinfo | awk '{print $4}'); IMPL=$(grep -m1 'CPU implementer' /proc/cpuinfo | awk '{print $4}')
case "$IMPL:$PART" in
  0x41:0xd0c) MODEL="Arm Neoverse-N1";; 0x41:0xd40) MODEL="Arm Neoverse-V1";; 0x41:0xd49) MODEL="Arm Neoverse-N2";;
  0x41:0xd4f) MODEL="Arm Neoverse-V2";; 0x61:*) MODEL="Apple silicon";; *) MODEL="implementer $IMPL part $PART";;
esac
PAC=0; any paca pacg && PAC=1
SHA3=0; has sha3 && SHA3=1
SHA512=0; has sha512 && SHA512=1
FRINT=0; has frint && FRINT=1
FLAGM=0; has flagm && FLAGM=1
FLAGM2=0; has flagm2 && FLAGM2=1
LRCPC2=0; has ilrcpc && LRCPC2=1
JSCVT=0; has jscvt && JSCVT=1
AUTO_CPUS=$((NCPU / 2)); [ $AUTO_CPUS -lt 2 ] && AUTO_CPUS=2; [ $AUTO_CPUS -gt 8 ] && AUTO_CPUS=8; [ $NCPU -le 1 ] && AUTO_CPUS=1
if [ "${1:-}" = --env ]; then
  echo "HOST_NCPU=$NCPU HOST_MEM_MB=$MEM_MB HOST_PAC=$PAC HOST_SHA3=$SHA3 HOST_SHA512=$SHA512 HOST_FRINT=$FRINT HOST_JSCVT=$JSCVT AUTO_CPUS=$AUTO_CPUS"
  exit 0
fi
row() { printf '  %-22s %-9s %s\n' "$1" "$2" "$3"; }
echo "host: $MODEL, $NCPU CPUs, $MEM_MB MB"
row "feature" "host" "how it is covered"
row "pointer auth (PAC)"  "$([ $PAC = 1 ] && echo native || echo missing)"    "$([ $PAC = 1 ] && echo 'hardware PAC for the kernel; disk binaries stay valid' || echo 'pacnull: PAC instructions become identity operations')"
row "FRINT32/64 (JSC)"    "$([ $FRINT = 1 ] && echo native || echo missing)"   "$([ $FRINT = 1 ] && echo - || echo 'EL0 emulation (patch 0019)')"
row "SHA-512 (BoringSSL)" "$([ $SHA512 = 1 ] && echo native || echo missing)"  "$([ $SHA512 = 1 ] && echo - || echo 'EL0 emulation (patch 0025)')"
row "SHA3 EOR3/BCAX/XAR"  "$([ $SHA3 = 1 ] && echo native || echo missing)"    "$([ $SHA3 = 1 ] && echo - || echo 'EL0 emulation')"
row "FlagM CFINV/XAFLAG"  "$([ $FLAGM = 1 ] && echo native || echo missing)"   "$([ $FLAGM = 1 ] && echo - || echo 'EL0 emulation')"
row "LRCPC2 LDAPUR"       "$([ $LRCPC2 = 1 ] && echo native || echo missing)"  "$([ $LRCPC2 = 1 ] && echo - || echo 'EL0 emulation')"
row "JSCVT FJCVTZS"       "$([ $JSCVT = 1 ] && echo native || echo missing)"   "$([ $JSCVT = 1 ] && echo - || echo 'EL0 emulation')"
echo "  suggested CPUS=$AUTO_CPUS (CPUS=auto); llvmpipe threads follow the guest's CPU count (plugin default, max 4)"
