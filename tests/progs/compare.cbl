      * relation conditions: numbers, strings of different lengths,
      * ordering, figurative constants, condition names
       IDENTIFICATION DIVISION.
       PROGRAM-ID. COMPARE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 S5              PIC X(5) VALUE "abc".
       01 S3              PIC X(3) VALUE "abc".
       01 S8              PIC X(8) VALUE "abcdefgh".
       01 S20             PIC X(20) VALUE "The quick brown fox".
       01 N               BINARY-LONG VALUE -1.
       01 U               BINARY-LONG UNSIGNED VALUE 4000000000.
       01 P               BINARY-LONG VALUE 2.
       01 L               BINARY-LONG VALUE 3.
       01 FLAG            PIC X VALUE "B".
          88 IS-A         VALUE "A".
          88 IS-AB        VALUES "A" "B".
          88 IS-LOW       VALUE "A" THRU "M".
       01 CODE-N          BINARY-LONG VALUE 15.
          88 SMALL        VALUE 1 THRU 9.
          88 TEEN         VALUE 13 THRU 19.
       PROCEDURE DIVISION.
           IF S5 = S3 DISPLAY "1 eq" ELSE DISPLAY "1 ne" END-IF
           IF S5 = "abc" DISPLAY "2 eq" ELSE DISPLAY "2 ne" END-IF
           IF S5 = "abc  " DISPLAY "3 eq" ELSE DISPLAY "3 ne" END-IF
           IF S5 = "abcd" DISPLAY "4 eq" ELSE DISPLAY "4 ne" END-IF
           IF S3 = "abcd" DISPLAY "5 eq" ELSE DISPLAY "5 ne" END-IF
           IF S3 < "abd" DISPLAY "6 lt" ELSE DISPLAY "6 ge" END-IF
           IF S8 > S5 DISPLAY "7 gt" ELSE DISPLAY "7 le" END-IF
           IF S8(1:3) = S3 DISPLAY "8 eq" ELSE DISPLAY "8 ne" END-IF
           IF S8(P:L) = "bcd" DISPLAY "9 eq" ELSE DISPLAY "9 ne" END-IF
           IF S8(P:L) NOT = "bce" DISPLAY "10 ne" END-IF
           IF S20 = "The quick brown fox" DISPLAY "11 eq" END-IF
           IF S20 NOT = "The quick brown cat" DISPLAY "12 ne" END-IF
           IF S20(5:5) >= "quick" AND S20(5:5) <= "quick"
               DISPLAY "13 between"
           END-IF
           IF S5(4:2) = SPACES DISPLAY "14 spaces" END-IF
           IF S5 NOT = SPACE DISPLAY "15 not spaces" END-IF
           IF S8(P:1) > "a" AND S8(P:1) < "c" DISPLAY "16 b" END-IF
           IF N < 0 DISPLAY "17 negative" END-IF
           IF U > 3000000000 DISPLAY "18 big unsigned" END-IF
           IF U > N DISPLAY "19 unsigned above -1" END-IF
           IF N + 1 = 0 DISPLAY "20 sum zero" END-IF
           IF P * L >= 6 AND NOT P > L DISPLAY "21 arithmetic" END-IF
           IF (P = 1 OR L = 3) AND (P = 2) DISPLAY "22 parens" END-IF
           IF NOT (P = 2 AND L = 4) DISPLAY "23 not" END-IF
           IF IS-A DISPLAY "24 A" ELSE DISPLAY "24 not A" END-IF
           IF IS-AB DISPLAY "25 A or B" END-IF
           IF IS-LOW DISPLAY "26 low" END-IF
           SET IS-A TO TRUE
           DISPLAY "27 " FLAG
           IF TEEN AND NOT SMALL DISPLAY "28 teen" END-IF
           IF P IS GREATER THAN 1 DISPLAY "29 greater" END-IF
           IF P IS LESS THAN OR EQUAL TO 2 DISPLAY "30 le" END-IF
           IF P EQUAL TO 2 DISPLAY "31 equal" END-IF
           IF CODE-N IS NOT LESS THAN 15 DISPLAY "32 not less" END-IF
           IF ZERO = P - 2 DISPLAY "33 zero" END-IF
           STOP RUN.
