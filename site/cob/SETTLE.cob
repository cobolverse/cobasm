       IDENTIFICATION DIVISION.
       PROGRAM-ID. SETTLE.
      *----------------------------------------------------------------
      * Puts the blocks where LAYOUT says, as rows of cob3d's CAST. It
      * runs on the CPU, when a program is new and while its blocks fly
      * in from above, in the order the assembler wrote them. A block
      * of the wall is turned about the upright, and one of the floor
      * lies on its back, so that its front looks up.
      *----------------------------------------------------------------
       DATA DIVISION.
       LOCAL-STORAGE SECTION.
       01 N                        PIC S9(9) COMP-5.
       01 R                        PIC S9(9) COMP-5.
       01 K                        PIC S9(9) COMP-5.
       01 LATE                     COMP-2.
       01 LEFT-TO-GO               COMP-2.
       01 HALF-TURN                COMP-2.
       LINKAGE SECTION.
       COPY CAST.
       01 ARRIVAL.
          05 ACTOR-TOTAL           PIC S9(9) COMP-5.
          05 ARRIVED               COMP-2.
       COPY PLACES.
       PROCEDURE DIVISION USING ACTOR-PLACES ACTOR-TURNS ARRIVAL
                                PLACES.
       MAIN-LINE.
           PERFORM SETTLE-A-BLOCK VARYING N FROM 1 BY 1
                   UNTIL N > ACTOR-TOTAL
           GOBACK.

       SETTLE-A-BLOCK.
           COMPUTE R = FUNCTION INTEGER((N - 1) / 1024) + 1
           COMPUTE K = FUNCTION MOD(N - 1, 1024) + 1
           COMPUTE LATE = (ARRIVED * 1.25 - (N - 1) / ACTOR-TOTAL
                        * 1.15) * 1.6
           COMPUTE LATE = FUNCTION MAX(0, FUNCTION MIN(1, LATE))
           COMPUTE LEFT-TO-GO = (1 - LATE) ** 3
           COMPUTE PLACE-X(R, K) = P-X(N) + LEFT-TO-GO * 9
                                 * FUNCTION SIN((N - 1) * 2.4)
           COMPUTE PLACE-Y(R, K) = P-Y(N) + LEFT-TO-GO * 26
           COMPUTE PLACE-Z(R, K) = P-Z(N) + LEFT-TO-GO * 22
           MOVE P-SIZE(N) TO PLACE-SIZE(R, K)
           IF LATE < 0.001
               MOVE 0 TO PLACE-SIZE(R, K)
           END-IF
           MOVE 0 TO TURN-X(R, K) TURN-Y(R, K) TURN-Z(R, K)
           IF P-LIES(N) > 0.5
               MOVE -0.70710678 TO TURN-X(R, K)
               MOVE 0.70710678 TO TURN-W(R, K)
           ELSE
      *        no block of the wall is turned by a quarter or more
               COMPUTE HALF-TURN = FUNCTION SQRT((1 + P-COS(N)) / 2)
               COMPUTE TURN-Y(R, K) = P-SIN(N) / (2 * HALF-TURN)
               MOVE HALF-TURN TO TURN-W(R, K)
           END-IF.
