<#
.SYNOPSIS
  Automated timestamped backup script for PostgreSQL + Qdrant (Phase 13).
  Never overwrites existing backups or snapshots; writes SHA-256 hashes.
#>
param(
    [string]$BackupRoot = "D:\Gen-Chatbot\backups\scheduled",
    [int]$RetentionDays = 14
)

$ErrorActionPreference = "Stop"
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$dest = Join-Path $BackupRoot $ts
New-Item -ItemType Directory -Force -Path $dest | Out-Null

# 1. PostgreSQL logical dump
$pgDump = Join-Path $dest "postgres_chatbot_db.sql"
docker exec chatbot-postgres pg_dump -U admin -d chatbot_db > $pgDump

# 2. Qdrant collection snapshot (does not overwrite existing snapshots)
$snapJson = Invoke-RestMethod -Method Post -Uri "http://localhost:6335/collections/chatbot_documents/snapshots?wait=true"
$snapName = $snapJson.result.name
$snapDest = Join-Path $dest $snapName
Invoke-WebRequest -Uri "http://localhost:6335/collections/chatbot_documents/snapshots/$snapName" -OutFile $snapDest

# 3. SHA-256 manifest
Get-ChildItem $dest | ForEach-Object {
    [PSCustomObject]@{
        File = $_.Name
        Bytes = $_.Length
        SHA256 = (Get-FileHash $_.FullName -Algorithm SHA256).Hash
    }
} | ConvertTo-Json | Out-File (Join-Path $dest "hashes.json") -Encoding utf8

Write-Output "Backup complete: $dest"
