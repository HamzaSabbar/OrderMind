SET search_path TO ordermind, public;
SELECT * FROM v_available_inventory WHERE item_code IN ('BOX001','P01','G01');
SELECT order_id,customer_id,product_id,history_id,last_delivery_date,proposed_unit_price,max_unit_price
  FROM v_order_context WHERE order_id = 'CMD001';
SELECT order_id, missing_fields FROM pending_orders WHERE clarification_required ORDER BY order_id;
SELECT machine_id, work_date, sum(minutes) AS regular_minutes_free
  FROM v_free_capacity WHERE NOT approval_required GROUP BY 1,2 ORDER BY 2,1;
SELECT customer_id,product_id,order_date,history_id FROM order_history WHERE customer_id='C001'
 ORDER BY order_date DESC,history_id DESC LIMIT 1;
SELECT d.document_id, c.clause, c.heading, c.content
 FROM documents d JOIN document_chunks c USING(document_id)
 WHERE customer_id = 'C001' ORDER BY c.clause;
