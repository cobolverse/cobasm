       IDENTIFICATION DIVISION.
       PROGRAM-ID. MANDELBROT.
      * The Mandelbrot set in fixed point: four decimals, no floats.
      * PICTURE-ROWS is a picture of it, one byte for each point.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 PICTURE-ROWS.
          05 PICTURE-ROW          OCCURS 20.
             10 POINT-AT          BINARY-CHAR UNSIGNED OCCURS 56.
       01 R                       PIC S9(4) COMP-5.
       01 C                       PIC S9(4) COMP-5.
       01 N                       PIC S9(4) COMP-5.
       01 A                       PIC S9(3)V9(6) COMP-5.
       01 B                       PIC S9(3)V9(6) COMP-5.
       01 X                       PIC S9(3)V9(6) COMP-5.
       01 Y                       PIC S9(3)V9(6) COMP-5.
       01 XX                      PIC S9(5)V9(6) COMP-5.
       01 YY                      PIC S9(5)V9(6) COMP-5.
       01 INKS                    PIC X(16) VALUE " .,-:;=+*oxOX#%@".
       01 PRINT-LINE              PIC X(56).
       PROCEDURE DIVISION.
       MAIN-LINE.
           PERFORM VARYING R FROM 1 BY 1 UNTIL R > 20
               COMPUTE B = (R - 10.5) * 0.12
               PERFORM ONE-POINT VARYING C FROM 1 BY 1 UNTIL C > 56
               DISPLAY PRINT-LINE
           END-PERFORM
           STOP RUN.

       ONE-POINT.
           COMPUTE A = (C - 40) * 0.055
           MOVE 0 TO X Y XX YY
           PERFORM VARYING N FROM 0 BY 1
                   UNTIL N > 62 OR XX + YY > 4
               COMPUTE Y = 2 * X * Y + B
               COMPUTE X = XX - YY + A
               COMPUTE XX = X * X
               COMPUTE YY = Y * Y
           END-PERFORM
           COMPUTE POINT-AT(R, C) = N * 4
           MOVE INKS(N / 4 + 1:1) TO PRINT-LINE(C:1).
