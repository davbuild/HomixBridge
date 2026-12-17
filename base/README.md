# base/ — factory originals / originales de fábrica

**EN** — Not versioned (the manufacturer's property; `android_part.img` is 1 GB). `python homix.py` creates them from your own
backup, which must come from an **unmodified** hub:

```bash
python homix.py                  # wizard: backup (mtkclient) -> base/ -> build -> flash
python homix.py extract <backup> # only cut the two partitions out of an existing full eMMC dump
```

**ES** — No se versionan (propiedad del fabricante; `android_part.img` pesa 1 GB). `python homix.py` los crea a partir de tu propio
backup, que debe ser de un hub **sin modificar**:

```bash
python homix.py                  # asistente: backup (mtkclient) -> base/ -> construir -> flashear
python homix.py extract <backup> # solo cortar las dos particiones de un volcado completo del eMMC
```

| File / Fichero | Partition / Partición | Size / Tamaño |
|---|---|---|
| `boot_part.img` | BOOTIMG `/dev/block/mmcblk0p7` (`0x1D00000`) | 16 MB |
| `android_part.img` | ANDROID `/dev/block/mmcblk0p19` (`0x8000000`, ext4) | 1 GB |

By hand / A mano:

```bash
dd if=homix_emmc_full.bin of=base/boot_part.img    bs=4096 skip=$((0x1D00000/4096)) count=4096
dd if=homix_emmc_full.bin of=base/android_part.img bs=1M   skip=128 count=1024
```

Reference / Referencia: factory boot sha1 `01309e94e58fc506176398fc98d53a6cf98a74bf` → `python homix.py build` gives
`35dde817133352d0e43203f295690dc895307340`.
