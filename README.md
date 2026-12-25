# OrderMind

OrderMind helps packaging manufacturers decide whether to accept, renegotiate, or reject a customer order. It checks whether the factory can produce and deliver the requested quantity on time while meeting its margin target.

The decision engine checks inventory, supplier lead times, machine schedules, shipping costs, and commercial rules. If the original terms are infeasible, it evaluates alternatives such as splitting the delivery or changing the quantity. The commercial manager makes the final decision.

## What the four agents do

OrderMind is designed around four agents that support the commercial manager from the first customer request to the final reply.

- **Order intake** turns an English or French message into a draft order. It checks past orders to resolve references like “the same boxes as last time” and flags missing or conflicting details.
- **Contract and policy investigation** finds the clauses that apply to the order, checks amendments and effective dates, and cites the source of each finding. It flags ambiguous terms for review.
- **Commercial negotiation** compares alternatives against the customer's priorities. It uses the decision engine to verify each option and explains the trade-offs in price, delivery time, and margin.
- **Commercial follow-up** drafts a quotation, clarification request, counteroffer, or internal approval request based on the decision. The manager reviews each draft before sending it.
