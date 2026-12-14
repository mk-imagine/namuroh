#!/bin/bash
# Production VM's data volume (#126, Stage 0's #68): ext4, labeled
# namuroh-data, mounted at /data by UUID. Docker keeps its data there
# (docker.sh), so it outlives the VM: a rebuild attaches the same volume.
# Idempotent: safe to re-run. Run as root, from the Mac:
#   ssh namuroh 'sudo bash -s' < infra/host/data-volume.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "data-volume.sh: run as root (sudo)" >&2; exit 1; }

# /data, as infra/storage.tf and infra/README.md name it.
DATA_LABEL=namuroh-data
DATA_MOUNT=/data

die() { echo "data-volume.sh: $*" >&2; exit 1; }

echo "== data volume -> $DATA_MOUNT"
# A volume formatted here before, on this VM or the one before a rebuild,
# carries the label: use it, never format it again.
mapfile -t labeled < <(blkid -c /dev/null -o device -t "LABEL=$DATA_LABEL" || true)
case ${#labeled[@]} in
  1) dev=${labeled[0]}; echo "found $dev, label $DATA_LABEL" ;;
  0)
    # Format only a disk that is completely blank: no partitions or holders,
    # and no signature of any kind. Refuse unless exactly one matches: a wrong
    # guess here wipes a disk.
    blank=() sizes=()
    while read -r d type size ro; do
      [ "$type" = disk ] && [ "$size" -gt 0 ] && [ "$ro" = 0 ] || continue
      [ "$(lsblk -nro NAME "$d" | wc -l)" -eq 1 ] || continue
      # blkid exits 2 when it finds nothing; anything else (a signature, an
      # ambiguous result, an error) means not blank. wipefs lists partition
      # tables and filesystems alike.
      rc=0; blkid -p "$d" >/dev/null 2>&1 || rc=$?
      [ "$rc" -eq 2 ] || continue
      sigs=$(wipefs --no-act --noheadings "$d" 2>/dev/null) || continue
      [ -z "$sigs" ] || continue
      blank+=("$d") sizes+=("$((size / 1024 / 1024 / 1024)) GiB")
    done < <(lsblk -dnprbo NAME,TYPE,SIZE,RO)
    [ "${#blank[@]}" -eq 1 ] || die "expected exactly one blank disk, found: ${blank[*]:-none}"
    dev=${blank[0]}
    echo "formatting $dev (${sizes[0]}) as ext4, label $DATA_LABEL"
    # stdin from /dev/null: this script itself arrives on stdin.
    mkfs.ext4 -q -L "$DATA_LABEL" -m 1 "$dev" </dev/null
    ;;
  *) die "more than one device is labeled $DATA_LABEL: ${labeled[*]}" ;;
esac

fstype=$(blkid -c /dev/null -s TYPE -o value "$dev" || true)
[ "$fstype" = ext4 ] || die "$dev is ${fstype:-no filesystem}, not ext4"
uuid=$(blkid -c /dev/null -s UUID -o value "$dev" || true)
[ -n "$uuid" ] || die "$dev has no UUID"

# By UUID: device names can change between boots. nofail: a missing volume
# must not stop the VM from booting, so admins can still get in. Docker
# won't start without it (docker.sh), rather than start empty on the boot
# volume.
existing=$(awk -v m="$DATA_MOUNT" '$1 !~ /^#/ && $2 == m' /etc/fstab)
if [ -z "$existing" ]; then
  echo "UUID=$uuid $DATA_MOUNT ext4 defaults,noatime,nofail,x-systemd.device-timeout=30s 0 2" >>/etc/fstab
  systemctl daemon-reload
elif [ "$(printf '%s\n' "$existing" | awk '{ print $1 }')" != "UUID=$uuid" ]; then
  die "/etc/fstab mounts something else at $DATA_MOUNT: $existing"
fi

mkdir -p "$DATA_MOUNT"
mountpoint -q "$DATA_MOUNT" || mount "$DATA_MOUNT"
mounted=$(findmnt -n -o UUID --mountpoint "$DATA_MOUNT" || true)
[ "$mounted" = "$uuid" ] || die "$DATA_MOUNT holds ${mounted:-nothing}, not UUID $uuid"

echo "== done"
df -h "$DATA_MOUNT"
