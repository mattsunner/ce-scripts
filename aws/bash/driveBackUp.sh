#!/bin/bash

# Exit on error
set -e

# Function to print usage
usage() {
  echo "Usage: $0 <SOURCE_PATH> <S3_BUCKET_PATH>"
  echo "Example: $0 /mnt/data s3://my-bucket/backup"
  exit 1
}

# Check arguments
if [ "$#" -ne 2 ]; then
  usage
fi

SOURCE_PATH="$1"
S3_BUCKET_PATH="$2"

# Check for aws CLI
if ! command -v aws >/dev/null 2>&1; then
  echo "Error: aws CLI not found. Please install it first."
  exit 2
fi

# Check for AWS credentials
if ! aws sts get-caller-identity >/dev/null 2>&1; then
  echo "Error: AWS CLI is not authenticated. Please run 'aws configure' or set credentials."
  exit 3
fi

# Check if source exists
if [ ! -d "$SOURCE_PATH" ]; then
  echo "Error: Source path '$SOURCE_PATH' does not exist or is not a directory."
  exit 4
fi

# Perform the backup using aws s3 sync
echo "Starting backup of $SOURCE_PATH to $S3_BUCKET_PATH ..."
aws s3 sync "$SOURCE_PATH" "$S3_BUCKET_PATH" --storage-class STANDARD_IA

echo "Backup completed