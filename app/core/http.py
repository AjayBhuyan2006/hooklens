"""HTTP constants shared by routers and the application setup."""

# List endpoints put the total number of matching rows in this response header
# (the body stays a plain JSON array). The browser may only read it because the
# CORS configuration lists it in expose_headers.
TOTAL_COUNT_HEADER = "X-Total-Count"
