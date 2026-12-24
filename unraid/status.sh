
#!/bin/bash

DATA_DIR="/mnt/user/appdata/dashboard/data"
OUTPUT_FILE="$DATA_DIR/status.json"
TEMP_FILE="$DATA_DIR/status.json.tmp"

mkdir -p "$DATA_DIR"

# Calculate CPU load from two measurements
# CPU load via mpstat
CPU=$(mpstat 1 1 | awk '/Average:/ && /all/ {print int(100-$NF); exit}')
CPU=${CPU:-0}

MEM_TOTAL=$(free -m | awk '/Mem:/ {print $2}')
MEM_USED=$(free -m | awk '/Mem:/ {print $3}')
UPTIME=$(uptime -p | sed 's/^up //')
DOCKER=$(docker ps -q | wc -l)

read STORAGE_TOTAL_KB STORAGE_USED_KB STORAGE_FREE_KB <<< "$(df -Pk /mnt/storage/Data | awk 'NR==2 {print $2, $3, $4}')"
STORAGE_TOTAL_BYTES=$((STORAGE_TOTAL_KB * 1024))
STORAGE_USED_BYTES=$((STORAGE_USED_KB * 1024))
STORAGE_FREE_BYTES=$((STORAGE_FREE_KB * 1024))

# Actual CPU temperature from coretemp
CPU_TEMP=$(sensors 2>/dev/null | awk '/^CPU Temp:/ {gsub(/[+°C]/, "", $3); print int($3); exit}')
CPU_TEMP=${CPU_TEMP:-0}

GPU_JSON=$(timeout 3 intel_gpu_top -J -s 1000 2>/dev/null | jq -s -c '.[-1] | {name: "Intel i915", render: ((.engines["Render/3D"].busy // 0) | round), video: ((.engines.Video.busy // 0) | round), video_enhance: ((.engines.VideoEnhance.busy // 0) | round)}' 2>/dev/null)
GPU_JSON=${GPU_JSON:-"{\"name\":\"Intel i915\",\"render\":0,\"video\":0,\"video_enhance\":0}"}
GPU_JSON=$(timeout 3 intel_gpu_top -J -s 1000 2>/dev/null | jq -s -c '.[-1] | {name: "Intel i915", render: ((.engines["Render/3D"].busy // 0) | round), video: ((.engines.Video.busy // 0) | round), video_enhance: ((.engines.VideoEnhance.busy // 0) | round)}' 2>/dev/null)
GPU_JSON=${GPU_JSON:-"{\"name\":\"Intel i915\",\"render\":0,\"video\":0,\"video_enhance\":0}"}
FANS_JSON=$(sensors 2>/dev/null | awk 'BEGIN {printf "["} /Array Fan:/ {name=(n++ == 0 ? "CPU-LUEFTER" : "GEHAEUSE-LUEFTER"); gsub(/RPM/, "", $3); gsub(/ /, "", $3); printf "%s{\"name\":\"%s\",\"rpm\":%s}", (n > 1 ? "," : ""), name, $3} END {print "]"}' )
FANS_JSON=${FANS_JSON:-"[]"}
# HDD temperatures
HDDS=$(for d in /dev/sd?; do
  smartctl -A "$d" 2>/dev/null |
    awk -v disk="$(basename "$d")" \
      '/Temperature_Celsius|Current Drive Temperature/ {print "\"" disk "\": " $10; exit}'
done | paste -sd, -)

# Unraid array status
ARRAY_STATUS=$(awk -F= '/^mdState=/ {gsub(/"/, "", $2); print $2}' /var/local/emhttp/var.ini 2>/dev/null)
ARRAY_STATUS=${ARRAY_STATUS:-UNKNOWN}

cat > "$TEMP_FILE" <<EOF
{
  "status": "online",
  "cpu": $CPU,
  "memory": {
    "used": $MEM_USED,
    "total": $MEM_TOTAL
  },
  "docker": $DOCKER,
  "storage": {
    "free_bytes": $STORAGE_FREE_BYTES,
    "used_bytes": $STORAGE_USED_BYTES,
    "total_bytes": $STORAGE_TOTAL_BYTES
  },
  "cpu_temp": $CPU_TEMP,
  "gpu": $GPU_JSON,
  "fans": $FANS_JSON,
  "array": "$ARRAY_STATUS",
  "hdds": { $HDDS },
  "uptime": "$UPTIME"
}
EOF

mv "$TEMP_FILE" "$OUTPUT_FILE"
