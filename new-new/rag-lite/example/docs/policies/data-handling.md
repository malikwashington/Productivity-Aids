# Data handling standard

Applies to every dataset a project touches.

## Classification

Every dataset carries one label: public, internal, confidential or restricted. The data-owner
assigns the label before the first load. Unlabelled data is treated as restricted.

## Retention

Raw extracts are kept for 30 days, then deleted. Curated tables follow the retention of the
source system. Deletion is logged with the request id and the approver role.

## Transfer

Restricted data never leaves the approved platform. Exports require a ticket approved by the
data-owner and the security-reviewer.
