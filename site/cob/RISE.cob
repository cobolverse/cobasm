       IDENTIFICATION DIVISION.
       PROGRAM-ID. RISE.
      *----------------------------------------------------------------
      * How far every block stands out, and how clear it is: the FORMS
      * of cob3d's CAST, written on the CPU for each frame. A block
      * stands out further the more has just happened to it. On the
      * floor, its height is also the byte itself.
      *
      * With GLASS, code that is neither SHOWN nor marked turns clear,
      * a little more in each frame, and back again without it.
      *
      * What is known of a byte is in its row's PAINT: the byte (R),
      * how long ago it was run or written (G) and read (B), where 1 is
      * now, and its mark (FLASH).
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 STAND-OUT                COMP-2 VALUE 1.5.
       01 TOWERS                   COMP-2 VALUE 4.2.
       78 HOW-CLEAR                VALUE 0.88.
       LOCAL-STORAGE SECTION.
       01 N                        PIC S9(9) COMP-5.
       01 R                        PIC S9(9) COMP-5.
       01 K                        PIC S9(9) COMP-5.
       01 WARM                     COMP-2.
       01 WANTED                   COMP-2.
       01 IS-NOW                   COMP-2.
       LINKAGE SECTION.
       COPY CAST.
       01 MOMENT.
          05 ACTOR-TOTAL           PIC S9(9) COMP-5.
          05 CODE-FIRST            PIC S9(9) COMP-5.
          05 GLASS                 PIC S9(9) COMP-5.
          05 SECONDS-STEP          COMP-2.
      * 1 for every byte that the COBOL line being shown became.
       01 SHOWN-TABLE.
          05 SHOWN                 PIC S9(4) COMP-5 OCCURS 28672.
       COPY PLACES.
       PROCEDURE DIVISION USING ACTOR-PAINTS ACTOR-FORMS MOMENT
                                SHOWN-TABLE PLACES.
       MAIN-LINE.
           PERFORM RAISE-A-BLOCK VARYING N FROM 1 BY 1
                   UNTIL N > ACTOR-TOTAL
           GOBACK.

       RAISE-A-BLOCK.
           COMPUTE R = FUNCTION INTEGER((N - 1) / 1024) + 1
           COMPUTE K = FUNCTION MOD(N - 1, 1024) + 1
           COMPUTE WARM = PAINT-B(R, K) * 0.55
           IF PAINT-G(R, K) > WARM
               MOVE PAINT-G(R, K) TO WARM
           END-IF
           IF P-LIES(N) > 0.5
               COMPUTE FORM-Z(R, K) = 0.22 + PAINT-R(R, K) * TOWERS
                                    + WARM * WARM * 0.8
           ELSE
               COMPUTE FORM-Z(R, K) = 0.3 + WARM * WARM * STAND-OUT
           END-IF
           MOVE 0 TO WANTED
           IF GLASS = 1 AND N > CODE-FIRST AND SHOWN(N) = 0
              AND PAINT-FLASH(R, K) < 0.5
               MOVE HOW-CLEAR TO WANTED
           END-IF
           MOVE FORM-CLEAR(R, K) TO IS-NOW
           IF IS-NOW < WANTED
               COMPUTE IS-NOW = IS-NOW + SECONDS-STEP * 3
               IF IS-NOW > WANTED
                   MOVE WANTED TO IS-NOW
               END-IF
           ELSE
               IF IS-NOW > WANTED
                   COMPUTE IS-NOW = IS-NOW - SECONDS-STEP * 3
                   IF IS-NOW < WANTED
                       MOVE WANTED TO IS-NOW
                   END-IF
               END-IF
           END-IF
           MOVE IS-NOW TO FORM-CLEAR(R, K).
