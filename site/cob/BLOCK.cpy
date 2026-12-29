      * BLOCK: what BYTES hands BYTE for every pixel of a block. ON-A
      * and ON-B run from -1 to 1 across a face; FACE-NO is 0 for the
      * front, 1 and 2 for the sides; HIGH-UP is 0 at the foot of a
      * side. DOTS is how many dots of a letter there are to a pixel.
       01 ON-FACE.
          05 ON-A                  COMP-1.
          05 ON-B                  COMP-1.
          05 FACE-NO               COMP-1.
          05 HIGH-UP               COMP-1.
       01 HANDED-FACTS.
          05 HF-VALUE              COMP-1.
          05 HF-WROTE              COMP-1.
          05 HF-READ               COMP-1.
          05 HF-MARK               COMP-1.
       01 HANDED-MORE.
          05 HM-INK                COMP-1.
          05 HM-LIGHT              COMP-1.
          05 HM-DOTS               COMP-1.
          05 HM-FAR                COMP-1.
