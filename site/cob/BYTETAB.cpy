      * BYTETAB: a row for each byte in the scene. PLACES never change
      * while a program runs; FACTS are new in every frame.
       01 BYTE-PLACES.
          05 PLACES-ROW OCCURS 28 TIMES.
             10 BYTE-PLACE OCCURS 1024 TIMES.
                15 BP-X            COMP-1.
                15 BP-Y            COMP-1.
                15 BP-Z            COMP-1.
                15 BP-SIZE         COMP-1.
       01 BYTE-TURNS.
          05 TURNS-ROW OCCURS 28 TIMES.
             10 BYTE-TURN OCCURS 1024 TIMES.
                15 BT-SIN          COMP-1.
                15 BT-COS          COMP-1.
                15 BT-LIES         COMP-1.
                15 BT-INK          COMP-1.
      * The byte, and how long ago it was run or written and read: 1
      * is now. MARK is 1 for a chosen byte, 2 for one pointed at.
       01 BYTE-FACTS.
          05 FACTS-ROW OCCURS 28 TIMES.
             10 BYTE-FACT OCCURS 1024 TIMES.
                15 BF-VALUE        COMP-1.
                15 BF-WROTE        COMP-1.
                15 BF-READ         COMP-1.
                15 BF-MARK         COMP-1.
      * Seconds since the program was put here, for its arrival.
       01 ARRIVED                  COMP-1.
       01 BYTE-TOTAL               COMP-1.
