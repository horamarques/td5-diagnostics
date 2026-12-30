# Discovery II Td5 diagnostics plan

1. Verify coolant decoding offline using the captured temperature response in the
   TD5-Dash protocol reference. Reject corrupt frames and unrelated responses.
2. On the Discovery II, identify the exact ELM327 adapter and check whether it
   can wake the Td5 ECU and return a valid StartCommunication response.
3. If the ELM327 cannot exchange Td5 frames, use an FT232RL USB KKL cable. Use
   the TD5-Dash K-line implementation as a reference for timing and framing.
4. Open a diagnostic session and request local identifier 0x1A. Feed the
   response to the same decoder and verify the reading on the vehicle.
