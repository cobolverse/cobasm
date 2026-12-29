       IDENTIFICATION DIVISION.
       PROGRAM-ID. AIM.
      *----------------------------------------------------------------
      * Which block is under the pointer? It runs on the CPU. The line
      * from the eye through the pixel is held against the front of
      * every block, and the nearest one it goes through is HIT-NO, 0
      * for none. (cob3d's own pick() knows the actors of a cast, and
      * these blocks are drawn from tables of their own.)
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 N                        PIC S9(9) COMP-5.
       01 WAY-X                    COMP-2.
       01 WAY-Y                    COMP-2.
       01 WAY-Z                    COMP-2.
       01 LEAN                     COMP-2.
       01 FAR-OFF                  COMP-2.
       01 D-X                      COMP-2.
       01 D-Y                      COMP-2.
       01 D-Z                      COMP-2.
       01 ALONG                    COMP-2.
       01 HALF                     COMP-2.
       01 OUT-BY                   COMP-2.
       LINKAGE SECTION.
       01 QUESTION.
          05 POINT-X               COMP-2.
          05 POINT-Y               COMP-2.
          05 HOW-MANY              PIC S9(9) COMP-5.
          05 HIT-NO                PIC S9(9) COMP-5.
          05 HIT-FAR               COMP-2.
       01 EYE.
          05 EYE-X                 COMP-2.
          05 EYE-Y                 COMP-2.
          05 EYE-Z                 COMP-2.
       COPY LOOK.
       01 PLACES.
          05 PLACE OCCURS 28672 TIMES.
             10 P-X                COMP-2.
             10 P-Y                COMP-2.
             10 P-Z                COMP-2.
             10 P-SIZE             COMP-2.
             10 P-SIN              COMP-2.
             10 P-COS              COMP-2.
             10 P-LIES             COMP-2.
             10 P-SPARE            COMP-2.
       PROCEDURE DIVISION USING QUESTION EYE LOOK PLACES.
       MAIN-LINE.
           COMPUTE D-X = POINT-X * VIEW-SPREAD * VIEW-ASPECT / 2
           COMPUTE D-Y = POINT-Y * VIEW-SPREAD / 2
           COMPUTE WAY-X = AHEAD-X + SIDE-X * D-X + OVER-X * D-Y
           COMPUTE WAY-Y = AHEAD-Y + SIDE-Y * D-X + OVER-Y * D-Y
           COMPUTE WAY-Z = AHEAD-Z + SIDE-Z * D-X + OVER-Z * D-Y
           MOVE 0 TO HIT-NO
           MOVE 1000000 TO HIT-FAR
           PERFORM TRY-A-BLOCK VARYING N FROM 1 BY 1 UNTIL N > HOW-MANY
           GOBACK.

       TRY-A-BLOCK.
           COMPUTE OUT-BY = P-SIZE(N) * 0.3
           IF P-LIES(N) > 0.5
               COMPUTE D-Y = P-Y(N) + OUT-BY - EYE-Y
               IF WAY-Y < -0.0001
                   COMPUTE FAR-OFF = D-Y / WAY-Y
                   COMPUTE ALONG = EYE-X + WAY-X * FAR-OFF - P-X(N)
                   COMPUTE D-Y = EYE-Z + WAY-Z * FAR-OFF - P-Z(N)
                   PERFORM KEEP-THE-NEAREST
               END-IF
           ELSE
               COMPUTE LEAN = WAY-X * P-SIN(N) + WAY-Z * P-COS(N)
               IF LEAN < -0.0001
                   COMPUTE D-X = P-X(N) + P-SIN(N) * OUT-BY - EYE-X
                   COMPUTE D-Z = P-Z(N) + P-COS(N) * OUT-BY - EYE-Z
                   COMPUTE FAR-OFF = (D-X * P-SIN(N) + D-Z * P-COS(N))
                                   / LEAN
                   COMPUTE ALONG = (WAY-X * FAR-OFF - D-X) * P-COS(N)
                                 - (WAY-Z * FAR-OFF - D-Z) * P-SIN(N)
                   COMPUTE D-Y = EYE-Y + WAY-Y * FAR-OFF - P-Y(N)
                   PERFORM KEEP-THE-NEAREST
               END-IF
           END-IF.

       KEEP-THE-NEAREST.
           COMPUTE HALF = P-SIZE(N) * 0.55
           IF FAR-OFF > 0 AND FAR-OFF < HIT-FAR
               IF FUNCTION ABS(ALONG) < HALF
                  AND FUNCTION ABS(D-Y) < HALF
                   MOVE N TO HIT-NO
                   MOVE FAR-OFF TO HIT-FAR
               END-IF
           END-IF.
