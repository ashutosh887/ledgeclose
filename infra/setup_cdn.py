"""CloudFront in front of the Lambda function URL.

Why: a page load from India to us-east-1 spends ~0.5 s per new connection on the TLS handshake alone.
CloudFront ends TLS at the nearest edge, keeps a warm connection to the origin, compresses responses and
serves the hashed JS/CSS from the edge cache. HTML and every /api/* call pass through uncached.

    uv run python infra/setup_cdn.py            # create or reuse; prints the https://<id>.cloudfront.net URL
    uv run python infra/setup_cdn.py --teardown # disable and delete

Env: RESOURCE_PREFIX, PROJECT_TAG_KEY, PROJECT_TAG_VALUE, FUNCTION_NAME (default ${RESOURCE_PREFIX}-fn),
AWS_RESOURCES_FILE (default out/aws_resources.json, the URL is recorded there).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import boto3

# AWS managed policies (fixed ids, documented by CloudFront)
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"
ALL_METHODS = {"Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
               "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}}


def names() -> dict:
    prefix = os.environ.get("RESOURCE_PREFIX", "ledgeclose")
    return {"prefix": prefix, "comment": f"{prefix}-cdn", "function": os.environ.get("FUNCTION_NAME", f"{prefix}-fn"),
            "tag": (os.environ.get("PROJECT_TAG_KEY", "project"), os.environ.get("PROJECT_TAG_VALUE", "ledgeclose"))}


def behavior(path: str | None, origin: str, cache: str) -> dict:
    b = {"TargetOriginId": origin, "ViewerProtocolPolicy": "redirect-to-https", "Compress": True,
         "AllowedMethods": ALL_METHODS, "CachePolicyId": cache}
    if cache == CACHING_DISABLED:
        b["OriginRequestPolicyId"] = ALL_VIEWER_EXCEPT_HOST
    if path:
        b["PathPattern"] = path
    return b


def distribution_config(origin_domain: str, comment: str) -> dict:
    oid = "lambda-url"
    return {
        "CallerReference": comment, "Comment": comment, "Enabled": True, "PriceClass": "PriceClass_All",
        "HttpVersion": "http2and3", "IsIPV6Enabled": True,
        "Origins": {"Quantity": 1, "Items": [{
            "Id": oid, "DomainName": origin_domain,
            "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only",
                                   "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                                   "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 60}}]},
        "DefaultCacheBehavior": behavior(None, oid, CACHING_DISABLED),
        "CacheBehaviors": {"Quantity": 2, "Items": [behavior("/assets/*", oid, CACHING_OPTIMIZED),
                                                     behavior("/help/*", oid, CACHING_OPTIMIZED)]},
    }


def find(cf, comment: str) -> dict | None:
    for page in cf.get_paginator("list_distributions").paginate():
        for d in (page.get("DistributionList") or {}).get("Items", []) or []:
            if d.get("Comment") == comment:
                return d
    return None


def setup() -> dict:
    n = names()
    url = boto3.client("lambda", region_name="us-east-1").get_function_url_config(FunctionName=n["function"])["FunctionUrl"]
    origin = urlparse(url).netloc
    cf = boto3.client("cloudfront")
    d = find(cf, n["comment"])
    if d is None:
        r = cf.create_distribution_with_tags(DistributionConfigWithTags={
            "DistributionConfig": distribution_config(origin, n["comment"]),
            "Tags": {"Items": [{"Key": n["tag"][0], "Value": n["tag"][1]}]}})
        d = r["Distribution"]
    out = {"cdn_id": d["Id"], "cdn_url": f"https://{d['DomainName']}", "origin": origin, "status": d.get("Status")}
    res = Path(os.environ.get("AWS_RESOURCES_FILE", "out/aws_resources.json"))
    cur = json.loads(res.read_text()) if res.exists() else {}
    cur.update(out)
    res.parent.mkdir(parents=True, exist_ok=True)
    res.write_text(json.dumps(cur, indent=1))
    return out


def teardown() -> dict:
    n = names()
    cf = boto3.client("cloudfront")
    d = find(cf, n["comment"])
    if d is None:
        return {"deleted": None}
    cfg = cf.get_distribution_config(Id=d["Id"])
    if cfg["DistributionConfig"]["Enabled"]:
        c = cfg["DistributionConfig"]
        c["Enabled"] = False
        cf.update_distribution(Id=d["Id"], IfMatch=cfg["ETag"], DistributionConfig=c)
    while cf.get_distribution(Id=d["Id"])["Distribution"]["Status"] != "Deployed":
        time.sleep(20)
    cf.delete_distribution(Id=d["Id"], IfMatch=cf.get_distribution_config(Id=d["Id"])["ETag"])
    return {"deleted": d["Id"]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--teardown", action="store_true")
    a = ap.parse_args()
    print(json.dumps(teardown() if a.teardown else setup(), indent=1))
    sys.exit(0)
