       IDENTIFICATION DIVISION.
       PROGRAM-ID. BYTES.
      *----------------------------------------------------------------
      * The vertex program: every byte of the program, the registers
      * and the stack is a block, and the GPU CALLs this eighteen
      * times for each: two triangles for its front and for the two
      * sides that the eye can see. A block stands out further the
      * more has just happened to it. On the floor, its height is also
      * the byte itself. When a program is new, its blocks fly in from
      * above, in the order the assembler wrote them.
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 STAND-OUT                COMP-1 VALUE 1.5.
          88 STAND-OUT-RANGE       VALUE 0 THRU 6.
       01 TOWERS                   COMP-1 VALUE 4.2.
          88 TOWERS-RANGE          VALUE 0 THRU 8.
       LOCAL-STORAGE SECTION.
       01 ROW-NO                   PIC S9(9) COMP-5.
       01 COL-NO                   PIC S9(9) COMP-5.
       01 CORNER                   PIC S9(9) COMP-5.
       01 FACE                     PIC S9(9) COMP-5.
       01 PLACE-IN.
          05 AT-X                  COMP-1.
          05 AT-Y                  COMP-1.
          05 AT-Z                  COMP-1.
          05 AT-SIZE               COMP-1.
       01 TURN-IN.
          05 T-SIN                 COMP-1.
          05 T-COS                 COMP-1.
          05 T-LIES                COMP-1.
          05 T-INK                 COMP-1.
       01 FACT-IN.
          05 F-VALUE               COMP-1.
          05 F-WROTE               COMP-1.
          05 F-READ                COMP-1.
          05 F-MARK                COMP-1.
      * The block's own ways: across, up and out.
       01 U-X                      COMP-1.
       01 U-Z                      COMP-1.
       01 V-X                      COMP-1.
       01 V-Y                      COMP-1.
       01 V-Z                      COMP-1.
       01 N-X                      COMP-1.
       01 N-Y                      COMP-1.
       01 N-Z                      COMP-1.
       01 A                        COMP-1.
       01 B                        COMP-1.
       01 PA                       COMP-1.
       01 PB                       COMP-1.
       01 PC                       COMP-1.
       01 SIDE-A                   COMP-1.
       01 SIDE-B                   COMP-1.
       01 HALF                     COMP-1.
       01 TALL                     COMP-1.
       01 WARM                     COMP-1.
       01 LATE                     COMP-1.
       01 LEFT-TO-GO               COMP-1.
       01 W-X                      COMP-1.
       01 W-Y                      COMP-1.
       01 W-Z                      COMP-1.
       LINKAGE SECTION.
       01 VERTEX.
          05 VERTEX-NO             PIC S9(9) COMP-5.
          05 INSTANCE-NO           PIC S9(9) COMP-5.
       COPY BYTETAB.
       COPY GPU.
       COPY LIGHTS.
       01 VIEW-SPREAD              COMP-1.
       01 SCREEN-H                 COMP-1.
       01 PLACE-OUT.
          05 CLIP-X                COMP-1.
          05 CLIP-Y                COMP-1.
          05 CLIP-Z                COMP-1.
          05 CLIP-W                COMP-1.
       COPY BLOCK.
       PROCEDURE DIVISION USING VERTEX PLACE-OUT ON-FACE HANDED-FACTS
                                HANDED-MORE.
       MAIN-LINE.
           COMPUTE ROW-NO = INSTANCE-NO / 1024 + 1
           COMPUTE COL-NO = FUNCTION MOD(INSTANCE-NO, 1024) + 1
           MOVE BYTE-PLACE(ROW-NO, COL-NO) TO PLACE-IN
           IF AT-SIZE < 0.001
               MOVE 2 TO CLIP-X CLIP-Y CLIP-Z
               MOVE 1 TO CLIP-W
               GOBACK
           END-IF
           MOVE BYTE-TURN(ROW-NO, COL-NO) TO TURN-IN
           MOVE BYTE-FACT(ROW-NO, COL-NO) TO FACT-IN
           PERFORM FIND-ITS-WAYS
           PERFORM FLY-IN
           PERFORM SIZE-IT
           PERFORM FIND-THE-CORNER
           PERFORM ONTO-THE-SCREEN
           PERFORM HAND-IT-ON
           GOBACK.

      * Standing, it is turned about the upright; lying, it looks up.
       FIND-ITS-WAYS.
           MOVE T-COS TO U-X
           COMPUTE U-Z = 0 - T-SIN
           IF T-LIES > 0.5
               MOVE 0 TO V-X V-Y N-X N-Z
               MOVE -1 TO V-Z
               MOVE 1 TO N-Y
           ELSE
               MOVE 0 TO V-X V-Z N-Y
               MOVE 1 TO V-Y
               MOVE T-SIN TO N-X
               MOVE T-COS TO N-Z
           END-IF.

       FLY-IN.
           COMPUTE LATE = ARRIVED * 1.25 - INSTANCE-NO / BYTE-TOTAL
                        * 1.15
           COMPUTE LATE = FUNCTION MAX(0, FUNCTION MIN(1, LATE * 1.6))
           COMPUTE LEFT-TO-GO = (1 - LATE) ** 3
           COMPUTE AT-Y = AT-Y + LEFT-TO-GO * 26
           COMPUTE AT-X = AT-X + LEFT-TO-GO * 9
                 * FUNCTION SIN(INSTANCE-NO * 2.4)
           COMPUTE AT-Z = AT-Z + LEFT-TO-GO * 22
           IF LATE < 0.001
               MOVE 0 TO AT-SIZE
           END-IF.

       SIZE-IT.
           COMPUTE HALF = AT-SIZE * 0.46
           COMPUTE WARM = FUNCTION MAX(F-WROTE, F-READ * 0.55)
           IF T-LIES > 0.5
               COMPUTE TALL = AT-SIZE * (0.22 + F-VALUE * TOWERS
                            + WARM * WARM * 0.8)
           ELSE
               COMPUTE TALL = AT-SIZE * (0.3 + WARM * WARM * STAND-OUT)
           END-IF.

       FIND-THE-CORNER.
           COMPUTE FACE = VERTEX-NO / 6
           COMPUTE CORNER = VERTEX-NO - FACE * 6
           MOVE -1 TO A B
           IF CORNER = 1 OR CORNER = 2 OR CORNER = 4
               MOVE 1 TO A
           END-IF
           IF CORNER = 2 OR CORNER = 4 OR CORNER = 5
               MOVE 1 TO B
           END-IF
      *    which side of the block the eye is on
           MOVE 1 TO SIDE-A SIDE-B
           IF (EYE-X - AT-X) * U-X + (EYE-Z - AT-Z) * U-Z < 0
               MOVE -1 TO SIDE-A
           END-IF
           IF (EYE-X - AT-X) * V-X + (EYE-Y - AT-Y) * V-Y
              + (EYE-Z - AT-Z) * V-Z < 0
               MOVE -1 TO SIDE-B
           END-IF
           EVALUATE FACE
               WHEN 0
                   COMPUTE PA = A * HALF
                   COMPUTE PB = B * HALF
                   MOVE TALL TO PC
               WHEN 1
                   COMPUTE PA = SIDE-A * HALF
                   COMPUTE PB = A * HALF
                   COMPUTE PC = (B + 1) * 0.5 * TALL
               WHEN OTHER
                   COMPUTE PA = A * HALF
                   COMPUTE PB = SIDE-B * HALF
                   COMPUTE PC = (B + 1) * 0.5 * TALL
           END-EVALUATE
           COMPUTE W-X = AT-X + U-X * PA + V-X * PB + N-X * PC
           COMPUTE W-Y = AT-Y + V-Y * PB + N-Y * PC
           COMPUTE W-Z = AT-Z + U-Z * PA + V-Z * PB + N-Z * PC.

       ONTO-THE-SCREEN.
           COMPUTE CLIP-X = VIEW-X(1) * W-X + VIEW-X(2) * W-Y
                          + VIEW-X(3) * W-Z + VIEW-X(4)
           COMPUTE CLIP-Y = VIEW-Y(1) * W-X + VIEW-Y(2) * W-Y
                          + VIEW-Y(3) * W-Z + VIEW-Y(4)
           COMPUTE CLIP-Z = VIEW-Z(1) * W-X + VIEW-Z(2) * W-Y
                          + VIEW-Z(3) * W-Z + VIEW-Z(4)
           COMPUTE CLIP-W = VIEW-W(1) * W-X + VIEW-W(2) * W-Y
                          + VIEW-W(3) * W-Z + VIEW-W(4).

      * One lamp, up and to the left; the sides get what they face.
       HAND-IT-ON.
           MOVE A TO ON-A
           MOVE B TO ON-B
           MOVE FACE TO FACE-NO
           COMPUTE HIGH-UP = (B + 1) * 0.5
           EVALUATE FACE
               WHEN 0
                   COMPUTE HM-LIGHT = 0.72 + N-Y * 0.18 + N-X * -0.2
               WHEN 1
                   COMPUTE HM-LIGHT = 0.42 - SIDE-A * U-X * 0.16
               WHEN OTHER
                   COMPUTE HM-LIGHT = 0.42 + SIDE-B * V-Y * 0.24
                                    - SIDE-B * V-Z * 0.05
           END-EVALUATE
           MOVE FACT-IN TO HANDED-FACTS
           MOVE T-INK TO HM-INK
           MOVE CLIP-W TO HM-FAR
      *    A front is 40 dots of the letters high.
           COMPUTE HM-DOTS = 40 * CLIP-W * VIEW-SPREAD
                           / (SCREEN-H * AT-SIZE).
