

## Task C

### P99 latency promQL
```promql
# A
# histogram_quantile(0.99, sum by (le) (rate(payment_request_duration_seconds_bucket[5m])))

# B
histogram_quantile(0.99, rate(http_request_duration_seconds_bucket{method="POST",handler="/payment"}[5m]))
```

### Error Rate
- A
```promql
sum(rate(payment_requests_total{status=~"5.."}[5m])) / sum(rate(payment_requests_total[5m]))
```
- B
```python
expr_5xx = (
    'sum(rate('
    'http_requests_total{'
    'method="POST",handler="/payment",code=~"5.."'
    '}[5m]))'
)
expr_total = (
    'sum(rate('
    'http_requests_total{'
    'method="POST",handler="/payment"'
    '}[5m]))'
)

r5 = _parse_result(_query_prometheus(expr_5xx))
rt = _parse_result(_query_prometheus(expr_total))
```


### RPS
```promql
# A
sum(rate(payment_requests_total[1m]))

# B
sum(rate(http_requests_total{method="POST",handler="/payment"}[5m]))
```