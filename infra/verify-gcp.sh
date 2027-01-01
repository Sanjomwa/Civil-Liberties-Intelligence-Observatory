#!/bin/bash
# verify-gcp.sh

PROJECT_ID="encoded-joy-485413-k5"
BUCKET="civil-liberties-data"
PROD_DS="civil_liberties_prod"
STAGING_DS="civil_liberties_staging"

echo "🔍 Verification for Kenya Civil Liberties & Censorship Observatory"
echo ""

echo "→ GCS Bucket"
gsutil ls -b gs://$BUCKET && echo "   ✅ Bucket exists" || echo "   ❌ Missing"

echo "→ BigQuery Datasets"
missing=0
for ds in "$PROD_DS" "$STAGING_DS"; do
    if out=$(bq show --dataset "$PROJECT_ID:$ds" 2>&1); then
        echo "   ✅ $ds exists"
    else
        echo "   ❌ $ds missing or not readable: $out"
        missing=1
    fi
done

echo ""
echo "If you see ✅ above, your infrastructure is ready!"
exit $missing