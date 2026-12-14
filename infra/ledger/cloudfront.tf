resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "cost-ledger-oac"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "auth" {
  name    = "cost-ledger-auth"
  runtime = "cloudfront-js-1.0"
  comment = "Requires ?key=<shared secret> to view the dashboard"
  publish = true
  code = templatefile("${path.module}/files/viewer_request.js.tmpl", {
    dashboard_access_key = var.dashboard_access_key
  })
}

# Security headers on every response (free). The page has one inline script (the chart,
# with data that changes daily, so no hash) and inline styles, and loads only Chart.js.
# No access logs on purpose: the key travels in the query string and would land in them.
resource "aws_cloudfront_response_headers_policy" "security" {
  name    = "cost-ledger-security-headers"
  comment = "Cost Ledger: CSP, HSTS, no referrer, no framing"

  security_headers_config {
    content_security_policy {
      content_security_policy = "default-src 'none'; script-src https://cdnjs.cloudflare.com 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
      override                = true
    }
    # The URL carries the key: it must never leave in a Referer header.
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = false
      preload                    = false
      override                   = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
  }
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  default_root_object = "index.html"
  comment             = "Cost Ledger dashboard"

  origin {
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_id                = "site-s3"
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    target_origin_id       = "site-s3"
    viewer_protocol_policy = "redirect-to-https"

    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # AWS managed: CachingDisabled
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.auth.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}
